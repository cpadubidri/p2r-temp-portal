"""
Pathways2Resilience Temperature Data Portal
--------------------------------------------
A simple Streamlit app that watches a local `data/` folder for GeoJSON files,
merges them by grid cell, auto-detects date columns (e.g. 2026_08_11_temp),
and displays them on an interactive map.

Just drop a new/updated GeoJSON file into `data/` and refresh the page (or
click the "Refresh data" button) — any new dates found in it will
automatically show up in the date filter.

Run with:
    streamlit run app.py
"""

import re
from pathlib import Path

import streamlit as st
import pandas as pd
import geopandas as gpd
import folium
import branca.colormap as cm
from folium.plugins import HeatMap
from streamlit_folium import st_folium

# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------
APP_DIR = Path(__file__).parent
DATA_DIR = APP_DIR / "data"
ASSETS_DIR = APP_DIR / "assets"

PROJECT_LOGO = ASSETS_DIR / "logo_project.png"
INSTITUTION1_LOGO = ASSETS_DIR / "logo_institution1.png"
INSTITUTION2_LOGO = ASSETS_DIR / "logo_institution2.png"

# Column that uniquely identifies a grid cell across files/dates.
KEY_COL = "gridID"

# Matches columns like "2026_08_11_temp" -> capture group "2026_08_11"
DATE_TEMP_PATTERN = re.compile(r"^(\d{4}_\d{2}_\d{2})_temp$")

ALL_DATES_LABEL = "All dates (average)"

st.set_page_config(
    page_title="Pathways2Resilience Temperature Portal",
    page_icon="🌍",
    layout="wide",
    initial_sidebar_state="expanded",
)

# --------------------------------------------------------------------------
# Styling — REFIRE-inspired teal / aqua / warm-earth palette
# --------------------------------------------------------------------------
st.markdown(
    """
    <style>
    :root {
        --deep-teal: #003135;
        --teal: #024950;
        --aqua: #0FA4AF;
        --pale-aqua: #AFDDE5;
        --earth: #964734;
        --warm-bg: #F4F1EA;
        --panel: #E7EFEC;
        --card: #FAF9F5;
        --line: #B9D0CC;
    }

    /* Keep the sidebar permanently visible; hide only Streamlit's collapse control. */
    button[data-testid="stSidebarCollapseButton"],
    [data-testid="stSidebarCollapseButton"] { display: none !important; }

    .stApp {
        background: var(--warm-bg);
        color: var(--deep-teal);
    }
    /* Hide Streamlit's own floating header. It was covering the custom title/logo band. */
    header[data-testid="stHeader"] {
        display: none !important;
    }
    section[data-testid="stSidebar"] {
        background: linear-gradient(180deg, #D8E7E3 0%, #E9EFEB 100%);
        border-right: 1px solid var(--line);
    }
    section[data-testid="stSidebar"] * { color: var(--deep-teal); }

    .block-container {
        padding-top: 0.35rem;
        padding-bottom: 0.15rem;
        padding-left: 0.8rem;
        padding-right: 0.8rem;
        max-width: 100%;
    }
    footer { visibility: hidden; }

    /* Compact top band so the complete dashboard fits on the loading screen. */
    .header-row {
        display: flex;
        align-items: center;
        gap: 0.7rem;
        padding: 0.12rem 0.65rem;
        min-height: 78px;
        height: 120px;
        background: linear-gradient(90deg, #F7F4ED 0%, #EDF5F3 62%, #AFDDE5 100%);
        border: 1px solid var(--line);
        border-bottom: 4px solid var(--teal);
        border-radius: 10px 10px 4px 4px;
        margin-bottom: 0.35rem;
        overflow: hidden;
    }
    .project-logo img {
        display: block;
        width: 188px;
        height: 188px;
        object-fit: contain;
        flex: 0 0 auto;
    }
    .app-title-wrap { min-width: 0; }
    .app-title {
        font-size: 2.6rem;
        font-weight: 750;
        color: var(--deep-teal);
        margin: 0;
        line-height: 1.05;
        letter-spacing: -0.02em;
    }
    .app-subtitle {
        margin-top: 0.10rem;
        color: var(--teal);
        font-size: 0.88rem;
        font-style: italic;
        line-height: 1.1;
    }

    div[data-testid="stIFrame"] iframe {
        border-radius: 10px;
        border: 1px solid var(--line);
    }

    /* Cards / metrics */
    div[data-testid="stMetric"], div[data-testid="stAlert"] {
        background: rgba(250,249,245,0.82);
        border: 1px solid var(--line);
        border-radius: 10px;
        padding: 0.48rem;
        box-shadow: 0 1px 4px rgba(0,49,53,0.05);
    }

    /* Buttons use the aqua accent from the reference palette. */
    .stButton > button {
        background: var(--aqua) !important;
        color: white !important;
        border: 1px solid #0B8E98 !important;
        border-radius: 7px !important;
    }
    .stButton > button:hover {
        background: var(--teal) !important;
        border-color: var(--teal) !important;
    }

    /* Compact footer for institution logos */
    .institution-footer {
        margin-top: 1rem;       /* more separation from map */
        height: 64px;
        min-height: 64px;
        padding: 0 0.75rem;
        border-top: 1px solid var(--line);
        background: #F7F4ED;
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 2rem;
        border-radius: 4px;
    }

    .institution-footer img {
        width: 415px;
        height: 60px;
        object-fit: contain;
        display: block;
    }

    /* Tighten default Streamlit vertical spacing. */
    [data-testid="stVerticalBlock"] { gap: 0.55rem; }
    h2, h3 { color: var(--deep-teal); }
    </style>
    """,
    unsafe_allow_html=True,
)

# --------------------------------------------------------------------------
# Data loading & merging
# --------------------------------------------------------------------------
def _data_signature():
    """Cheap fingerprint of the data folder (filenames + mtimes + sizes) so
    Streamlit only reloads/re-merges when files actually change."""
    files = sorted(DATA_DIR.glob("*.geojson"))
    return tuple((f.name, f.stat().st_mtime, f.stat().st_size) for f in files)


@st.cache_data(show_spinner="Loading temperature data...")
def load_and_merge_data(signature):
    files = sorted(DATA_DIR.glob("*.geojson"))
    if not files:
        return None, [], []

    merged = None
    all_date_keys = set()
    loaded_files = []

    for f in files:
        try:
            gdf = gpd.read_file(f)
        except Exception as e:
            st.warning(f"Could not read {f.name}: {e}")
            continue

        if KEY_COL not in gdf.columns:
            st.warning(f"Skipping {f.name}: missing '{KEY_COL}' column.")
            continue

        date_cols = [c for c in gdf.columns if DATE_TEMP_PATTERN.match(c)]
        date_keys = [DATE_TEMP_PATTERN.match(c).group(1) for c in date_cols]
        n_cols = [c for c in gdf.columns if c.endswith("_n")]
        all_date_keys.update(date_keys)
        loaded_files.append(f.name)

        keep_cols = [KEY_COL] + date_cols + n_cols
        subset = gdf[keep_cols + ["geometry"]].copy()

        if merged is None:
            merged = subset
        else:
            merged = merged.merge(subset, on=KEY_COL, how="outer", suffixes=("", "_new"))
            if "geometry_new" in merged.columns:
                merged["geometry"] = merged["geometry"].combine_first(merged["geometry_new"])
                merged.drop(columns=["geometry_new"], inplace=True)
            for col in list(merged.columns):
                if col.endswith("_new"):
                    base = col[:-4]
                    if base in merged.columns:
                        merged[base] = merged[col].combine_first(merged[base])
                    else:
                        merged[base] = merged[col]
                    merged.drop(columns=[col], inplace=True)

    if merged is None:
        return None, [], []

    merged = gpd.GeoDataFrame(merged, geometry="geometry", crs="EPSG:4326")
    date_list = sorted(all_date_keys)
    return merged, date_list, loaded_files


@st.cache_data(show_spinner=False)
def get_geojson_dict(signature):
    """Serialize the merged GeoDataFrame to a GeoJSON-able dict once per data
    change, instead of re-serializing thousands of polygons on every click."""
    gdf, date_list, _ = load_and_merge_data(signature)
    if gdf is None:
        return None
    import json
    return json.loads(gdf.to_json())


# --------------------------------------------------------------------------
# Map building (cached as a resource so clicking a cell doesn't rebuild
# the whole map from scratch — only filter changes do)
# --------------------------------------------------------------------------
def build_map(signature, temp_col: str, n_col: str, style: str, min_t: float, max_t: float, caption: str):
    # NOTE: intentionally NOT cached with st.cache_resource. Reusing the same
    # folium.Map python object across reruns means the browser gets the exact
    # same Leaflet container id sent again on every interaction (e.g. every
    # map click triggers a Streamlit rerun) — Leaflet then throws "Map
    # container is already initialized" and the iframe goes blank. A fresh
    # Map is cheap to build here because the expensive part (GeoJSON
    # serialization) is already cached in get_geojson_dict().
    gdf, date_list, _ = load_and_merge_data(signature)
    geojson_dict = get_geojson_dict(signature)  # cache_data returns a fresh copy, safe to mutate

    if temp_col == "_avg_temp":
        # "All dates" view: compute a row-wise average and inject it into the
        # cached GeoJSON dict, since folium reads fields from there, not the gdf.
        temp_cols = [f"{d}_temp" for d in date_list]
        avg_series = gdf[temp_cols].apply(pd.to_numeric, errors="coerce").mean(axis=1, skipna=True)
        avg_by_key = dict(zip(gdf[KEY_COL], avg_series))
        for feat in geojson_dict["features"]:
            val = avg_by_key.get(feat["properties"].get(KEY_COL))
            feat["properties"]["_avg_temp"] = None if pd.isna(val) else round(float(val), 2)

    bounds = gdf.total_bounds  # minx, miny, maxx, maxy
    center = [(bounds[1] + bounds[3]) / 2, (bounds[0] + bounds[2]) / 2]

    m = folium.Map(location=center, tiles="CartoDB positron", control_scale=True)
    # Fit the initial view to the full GeoJSON extent instead of using a fixed zoom.
    m.fit_bounds([[bounds[1], bounds[0]], [bounds[3], bounds[2]]], padding=(20, 20))

    colormap = cm.LinearColormap(
        colors=["#024950", "#0FA4AF", "#AFDDE5", "#F2C879", "#D9794A", "#964734"],
        vmin=min_t,
        vmax=max_t,
        caption=caption,
    )

    has_n = n_col in gdf.columns
    tooltip_fields = [KEY_COL, temp_col] + ([n_col] if has_n else [])
    tooltip_aliases = ["Grid ID:", "Temp:"] + (["Samples:"] if has_n else [])

    if style == "Choropleth (grid colors)":
        def style_function(feature):
            val = feature["properties"].get(temp_col)
            if val is None:
                return {"fillColor": "#BBCEB6", "color": "#B9D0CC", "weight": 0.4, "fillOpacity": 0.35}
            return {"fillColor": colormap(val), "color": "#F7F4ED", "weight": 0.45, "fillOpacity": 0.82}

        folium.GeoJson(
            geojson_dict,
            style_function=style_function,
            highlight_function=lambda f: {"weight": 2, "color": "#003135"},
            tooltip=folium.GeoJsonTooltip(fields=tooltip_fields, aliases=tooltip_aliases),
            name="Grid cells",
        ).add_to(m)
        colormap.add_to(m)
        # Branca/Folium places the color legend near the top by default.
        # Move it to the bottom-right of the map.
        m.get_root().html.add_child(folium.Element("""
        <style>
        .legend.leaflet-control {
            top: auto !important;
            left: auto !important;
            right: 12px !important;
            bottom: 28px !important;
        }
        </style>
        """))

    else:  # Heatmap (density)
        heat_data = []
        for feat in geojson_dict["features"]:
            val = feat["properties"].get(temp_col)
            if val is None:
                continue
            geom = feat["geometry"]
            coords = geom["coordinates"][0][0] if geom["type"] == "MultiPolygon" else geom["coordinates"][0]
            xs = [c[0] for c in coords]
            ys = [c[1] for c in coords]
            heat_data.append([sum(ys) / len(ys), sum(xs) / len(xs), float(val)])
        HeatMap(heat_data, radius=25, blur=20, max_zoom=18).add_to(m)

        folium.GeoJson(
            geojson_dict,
            style_function=lambda f: {"fillOpacity": 0, "weight": 0.3, "color": "#888888"},
            tooltip=folium.GeoJsonTooltip(fields=tooltip_fields, aliases=tooltip_aliases),
            name="Grid cells (click layer)",
        ).add_to(m)

    folium.LayerControl().add_to(m)
    return m


# --------------------------------------------------------------------------
# Header — title + logos (single flex row, base64-embedded so it can't get
# clipped by column/negative-margin layout quirks)
# --------------------------------------------------------------------------
import base64

def _img_tag(path: Path) -> str:
    if not path.exists():
        return ""
    b64 = base64.b64encode(path.read_bytes()).decode()
    return f'<img src="data:image/png;base64,{b64}" alt="logo" />'

st.markdown(
    f"""
    <div class="header-row">
        <div class="project-logo">{_img_tag(PROJECT_LOGO)}</div>
        <div class="app-title-wrap">
            <div class="app-title">P2R : Urban Temperature Mapping</div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# --------------------------------------------------------------------------
# Load data
# --------------------------------------------------------------------------
signature = _data_signature()
gdf, date_list, loaded_files = load_and_merge_data(signature)

if gdf is None or not date_list:
    st.info(
        f"No temperature data found yet. Drop a `.geojson` file into "
        f"`{DATA_DIR.relative_to(APP_DIR)}/` and refresh."
    )
    st.stop()

# --------------------------------------------------------------------------
# Sidebar — filters (defined before the map, since the map depends on them)
# --------------------------------------------------------------------------
st.sidebar.header("Filters")

if st.sidebar.button("🔄 Refresh data"):
    st.cache_data.clear()
    st.rerun()

date_labels = [ALL_DATES_LABEL] + [d.replace("_", "-") for d in date_list]
selected_label = st.sidebar.selectbox("Date", options=date_labels, index=len(date_labels) - 1)

style = st.sidebar.radio("Visualization style", ["Choropleth (grid colors)", "Heatmap (density)"])

if selected_label == ALL_DATES_LABEL:
    temp_cols = [f"{d}_temp" for d in date_list]
    gdf = gdf.copy()
    gdf["_avg_temp"] = gdf[temp_cols].mean(axis=1, skipna=True)
    temp_col, n_col = "_avg_temp", "_avg_n"
    colorbar_caption = "Average temperature across all dates (°)"
else:
    selected_date = date_list[date_labels.index(selected_label) - 1]
    temp_col = f"{selected_date}_temp"
    n_col = f"{selected_date}_n"
    colorbar_caption = f"Temperature (°) — {selected_label}"

valid_temps = pd.to_numeric(gdf[temp_col], errors="coerce").dropna()
if valid_temps.empty:
    st.warning(f"No temperature values available for {selected_label}.")
    st.stop()

data_min, data_max = float(valid_temps.min()), float(valid_temps.max())
min_t, max_t = st.sidebar.slider(
    "Color scale range (°)",
    min_value=float(min(data_min, 0)),
    max_value=float(max(data_max, data_min + 1)),
    value=(data_min, data_max),
)

st.sidebar.markdown("---")
st.sidebar.metric("Grid cells with data", f"{int(valid_temps.count())} / {len(gdf)}")
st.sidebar.metric("Avg temp", f"{valid_temps.mean():.1f}°")
st.sidebar.metric("Min / Max", f"{valid_temps.min():.1f}° / {valid_temps.max():.1f}°")

# --------------------------------------------------------------------------
# Main — map on the left, clicked-grid details on the right
# --------------------------------------------------------------------------
map_col, detail_col = st.columns([4.3, 1.25], gap="medium")

with map_col:
    fmap = build_map(signature, temp_col, n_col, style, min_t, max_t, colorbar_caption)
    map_state = st_folium(
        fmap,
        height=740,
        use_container_width=True,
        returned_objects=["last_active_drawing"],
    )

with detail_col:
    st.subheader("Selected grid cell")
    clicked = map_state.get("last_active_drawing") if map_state else None

    if clicked and clicked.get("properties"):
        props = clicked["properties"]
        st.write(f"**Grid ID:** {props.get(KEY_COL, 'N/A')}")

        rows = []
        for d in date_list:
            rows.append({
                "date": d.replace("_", "-"),
                "temp": props.get(f"{d}_temp"),
                "samples": props.get(f"{d}_n"),
            })
        hist_df = pd.DataFrame(rows).set_index("date")
        hist_df["temp"] = pd.to_numeric(hist_df["temp"], errors="coerce")
        hist_df["samples"] = pd.to_numeric(hist_df["samples"], errors="coerce")

        current_val = pd.to_numeric(pd.Series([props.get(temp_col)]), errors="coerce").iloc[0]
        st.metric(
            f"Temp — {selected_label}",
            f"{current_val:.1f}°" if pd.notna(current_val) else "No data",
        )

        st.dataframe(hist_df, use_container_width=True)

        chart_series = hist_df["temp"].dropna()
        if not chart_series.empty:
            st.line_chart(chart_series)
        else:
            st.caption("No temperature history available yet for this cell.")
    else:
        st.info("Click a grid cell on the map to see its details here.")


# --------------------------------------------------------------------------
# Institution logos — footer
# --------------------------------------------------------------------------
st.markdown(
    f"""
    <div class="institution-footer">
        <div>{_img_tag(INSTITUTION1_LOGO)}</div>
        <div>{_img_tag(INSTITUTION2_LOGO)}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
