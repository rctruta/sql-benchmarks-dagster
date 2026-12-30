import os
import polars as pl
import pandas as pd
import plotly.express as px
from dagster import asset, AssetExecutionContext, MetadataValue, MaterializeResult, DagsterEventType, EventRecordsFilter

from ..constants import RESULTS_DIR, REPORTS_DIR
from ..utils.common import load_context
from .benchmark_factory import benchmark_assets
import glob
import json

all_benchmark_keys = [key for asset_def in benchmark_assets for key in asset_def.keys]

# ==========================================
# 1. PURE LOGIC (Testable)
# ==========================================
    # Use environment-aware path resolution
def parse_fragments_to_records(experiment_id):
    """
    Scans the results directory for the given experiment_id
    and parses all fragment JSONs into a flat list of records.
    """
    # Look into the isolated experiment folder as per specification
    fragments_pattern = os.path.join(RESULTS_DIR, experiment_id, "fragments", "*.json")
    fragment_files = glob.glob(fragments_pattern)
    
    records = []
    
    for fpath in fragment_files:
        try:
            with open(fpath, "r") as f:
                data = json.load(f)
            
            meta = data.get("meta", {})
            metrics = data.get("metrics", {})
            params = data.get("parameters", {})
            
            if meta.get("experiment_id") != experiment_id:
                continue

            asset_name = meta.get("asset", "unknown_asset")
            
            # Extract Partition from Filename: asset_name__PARTITION.json
            filename = os.path.basename(fpath)
            partition_name = "default"
            
            # Logic: Split by asset_name + "__"
            # It's safer to use the known separator "__"
            if "__" in filename:
                # Remove extension
                name_no_ext = os.path.splitext(filename)[0]
                parts = name_no_ext.split("__")
                if len(parts) >= 2:
                    partition_name = parts[-1]
            
            # DNF fragments have duration_seconds=None; preserve as None in the CSV
            # so downstream analysis can distinguish "timed out" from "0ms".
            raw_duration = metrics.get("duration_seconds")
            duration_val = float(raw_duration) if raw_duration is not None else None

            # Per-replication spread (older fragments lack durations_raw)
            raw_list = metrics.get("durations_raw") or []
            duration_min = min(raw_list) if raw_list else duration_val
            duration_max = max(raw_list) if raw_list else duration_val

            row = {
                "Asset": asset_name,
                "Partition": partition_name,
                "Duration": duration_val,
                "Duration_Min": duration_min,
                "Duration_Max": duration_max,
                "DNF": bool(metrics.get("dnf", False)),
                "Engine": str(meta.get("engine", "Unknown")),
                # None (blank in CSV) when the experiment has no 'rows'
                # dimension (e.g. TPC-H uses scale_factor) — 0 must never
                # be the disguise for "absent".
                "Rows": int(params["rows"]) if "rows" in params else None,
                "Selectivity": float(params.get("derived_selectivity", 0.0) or 0.0)
            }
            if metrics.get("duration_p95") is not None:
                row["Duration_P95"] = float(metrics["duration_p95"])
            if metrics.get("duration_iqr") is not None:
                row["Duration_IQR"] = float(metrics["duration_iqr"])
            if metrics.get("output_bytes") is not None:
                row["Output_Bytes"] = int(metrics["output_bytes"])
            if metrics.get("peak_rss_bytes") is not None:
                row["Peak_RSS_MB"] = round(int(metrics["peak_rss_bytes"]) / (1024 * 1024), 2)
            if metrics.get("init_seconds") is not None:
                row["Init_Seconds"] = round(float(metrics["init_seconds"]), 6)
            if metrics.get("write_seconds") is not None:
                row["Write_Seconds"] = round(float(metrics["write_seconds"]), 6)
            if metrics.get("http_requests") is not None:
                row["HTTP_Requests"] = int(metrics["http_requests"])
            if metrics.get("http_range_requests") is not None:
                row["HTTP_Range_Requests"] = int(metrics["http_range_requests"])
            if metrics.get("http_bytes_transferred") is not None:
                row["HTTP_Bytes_Transferred"] = int(metrics["http_bytes_transferred"])
            if metrics.get("simulated_network_seconds") is not None:
                row["Simulated_Network_Seconds"] = round(float(metrics["simulated_network_seconds"]), 6)
            if metrics.get("interleaved") is not None:
                row["Interleaved"] = bool(metrics["interleaved"])
            # Note: the old 'System' column (engine + disk_type label) was
            # removed as a duplicate of 'Engine'; disk_type survives as its
            # own column via the parameter merge below.

            # Merge ALL parameters into the row (Dynamic Columns)
            # This ensures 'null_probability' etc appear in CSV.
            # Case-insensitive guard: 'rows' must not duplicate 'Rows'.
            existing = {c.lower() for c in row}
            for k, v in params.items():
                # Skip nested structures (e.g. engine_params) — they aren't
                # plottable dimensions and become unhashable DataFrame columns
                # that break column-wise ops like nunique().
                if isinstance(v, (dict, list)):
                    continue
                if k.lower() not in existing:
                    row[k] = v

            records.append(row)
            
        except Exception as e:
            print(f"Skipping malformed fragment {fpath}: {e}")
            continue
            
    return records

# ==========================================
# 2. THE ASSET (Orchestration)
# ==========================================
@asset(
    deps=all_benchmark_keys,
    group_name="reporting",
    description="Generates a Multi-View Dashboard."
)
def performance_dashboard(context: AssetExecutionContext):
    instance = context.instance
    try:
        CTX = load_context()
        EXP_ID = CTX['meta'].get("experiment_id", "unknown")
    except Exception:
        context.log.warning("Could not read active context.")
        return

    # 1. FETCH & PARSE (New Logic)
    records = parse_fragments_to_records(EXP_ID)

    if not records:
        context.log.info(f"No records found for experiment: {EXP_ID}")
        return

    # 3. PREPARE DATA
    df = pl.DataFrame(records)
    
    # Deduplicate: Keep last run for same (Asset, Partition, Engine)
    # Rows might technically differ but Partition should cover it.
    unique_keys = ["Asset", "Partition", "Engine", "Rows"]
    # Filter keys that actually exist (to be safe if Partition is missing in legacy)
    unique_keys = [k for k in unique_keys if k in df.columns]
    
    df = df.unique(subset=unique_keys, keep="last").sort("Rows")
    pldf = df.to_pandas()

    # 3.5 SANITIZE DATA (The "Gas in the Trunk")
    # ------------------------------------------
    # Drop columns that are effectively "Null" or "Default" across the entire dataset
    # This prevents "Selectivity=0.0" from appearing in titles when it wasn't used.
    
    cols_to_drop = []
    for col in pldf.columns:
        if col in ["Asset", "Engine", "Partition", "Duration"]:
            continue
            
        # Check if column is all null or all default (0.0 for float, 0 for int)
        is_all_null = pldf[col].isnull().all()
        is_all_zero = (pldf[col] == 0).all() and pd.api.types.is_numeric_dtype(pldf[col])
        is_single_value = pldf[col].nunique() <= 1
        
        # Heuristic: If it's 0 everywhere, it's likely a parser default, UNLESS it's "Rows" (which shouldn't be 0)
        # or if the user explicitly set 0. But for Selectivity/Skew, 0 is often "Not Used".
        if col != "Rows" and (is_all_null or is_all_zero):
             cols_to_drop.append(col)
        # Also drop constant columns from the "Matrix Params" consideration (but keep in DF for reference if needed?)
        # Actually, simpler to just drop them from the DF used for plotting considerations.
    
    if cols_to_drop:
        context.log.info(f"Dropping irrelevant/default columns: {cols_to_drop}")
        pldf = pldf.drop(columns=cols_to_drop)

    # Fill NaNs in remaining parameters to prevent fragmentation
    # e.g. if 'null_probability' is present in some rows but NaN in others, fill with 0 via Polars upstream or Pandas here.
    # For numeric params, 0 is usually safe default for "parameter not present".
    numeric_cols = pldf.select_dtypes(include=['number']).columns
    pldf[numeric_cols] = pldf[numeric_cols].fillna(0)

    # 4. RENDER (Visualization - Matrix Explorer)
    figures_html = []
    plotlyjs_included = False

    def _append_figure(fig):
        nonlocal plotlyjs_included
        include_js = "cdn" if not plotlyjs_included else False
        figures_html.append(fig.to_html(full_html=False, include_plotlyjs=include_js))
        plotlyjs_included = True
    
    # Identify Matrix Parameters (numeric columns that aren't fixed labels)
    excluded_cols = {"Asset", "Partition", "Duration", "Duration_Min", "Duration_Max", "Output_Bytes", "Engine"}
    matrix_params = [c for c in pldf.columns if c not in excluded_cols and pd.api.types.is_numeric_dtype(pldf[c])]
    
    context.log.info(f"Matrix Params Detected: {matrix_params}")
    if "null_probability" in pldf.columns:
         context.log.info(f"Unique Null Probs: {pldf['null_probability'].unique().tolist()}")

    # -------------------------------------------------------------------------
    # 1. Comparison by Engine (The Basics)
    # -------------------------------------------------------------------------
    try:
        # Side-by-Side Engine Comparison (Fixed Rows Scaling)
        # Check if "Rows" is a parameter, as it's the standard X-axis
        if "Rows" in matrix_params:
             fig_compare = px.line(
                pldf, 
                x="Rows", 
                y="Duration", 
                color="Engine", 
                line_dash="Asset", 
                symbol="Engine",
                log_x=True,
                log_y=True,
                markers=True,
                title="<b>Global Comparison</b>: Engine Scaling (Rows vs Duration)"
            )
             _append_figure(fig_compare)
    except Exception as e:
         context.log.warning(f"Global Plot Error: {e}")

    # -------------------------------------------------------------------------
    # 2. DYNAMIC DISCOVERY ENGINE (The "Smart Logic")
    # -------------------------------------------------------------------------
    unique_systems = sorted(pldf["Engine"].unique())
    
    for system in unique_systems:
        system_df = pldf[pldf["Engine"] == system].copy()
        
        # A. Discover Roles
        # -----------------
        # Candidates for X-Axis: Numeric params with > 1 unique value
        x_candidates = []
        for p in matrix_params:
            if system_df[p].nunique() > 1:
                x_candidates.append(p)
        
        # Heuristic: Prefer "Rows" if available, else param with max cardinality
        if "Rows" in x_candidates:
            x_axis = "Rows"
        elif x_candidates:
            # Pick max cardinality
            x_axis = max(x_candidates, key=lambda c: system_df[c].nunique())
        else:
            # Fallback if nothing varies (single point)
            x_axis = matrix_params[0] if matrix_params else "Asset"

        # B. Classify Remaining Parameters (Series vs Slices)
        # ---------------------------------------------------
        other_params = [p for p in matrix_params if p != x_axis]
        
        # Slices: High Cardinality OR Orthogonal Dimensions we want to isolate
        # Series: Low Cardinality dimensions we want to compare on one chart
        
        slice_params = []
        series_params = ["Asset"] # Always compare Assets (Logic) on same chart
        
        for p in other_params:
            # Exclude parameters that are just case variants of X-Axis (Rows vs rows)
            if p.lower() == x_axis.lower():
                continue
                
            unique_count = system_df[p].nunique()
            # If it has only 1 value, it doesn't matter (it's fixed context), 
            # but we can treat it as a Slice to be safe/explicit in title.
            # If it has many values (>5), slice it to avoid clutter.
            # If it has few values (2-5), add to SERIES (lines).
            if unique_count > 5:
                slice_params.append(p)
            elif unique_count > 1:
                series_params.append(p)
            else:
                # It's a fixed value, add to slice context implicitly
                slice_params.append(p)

        # C. Generate Plots via Slicing
        # -----------------------------
        # Group by all slice parameters to create distinct scenarios
        if slice_params:
            # Sort to ensure consistent grouping order
            slice_params = sorted(slice_params)
            grouped = system_df.groupby(slice_params)
        else:
            grouped = [((), system_df)]

        for group_keys, slice_df in grouped:
            if not isinstance(group_keys, tuple):
                group_keys = (group_keys,)
            
            # 1. Build Title
            title_parts = [f"<b>{system}</b>: Varying <b>{x_axis}</b>"]
            if slice_params:
                ctx_str = ", ".join([f"{k}={v}" for k, v in zip(slice_params, group_keys)])
                title_parts.append(f"<span style='font-size:12px'>({ctx_str})</span>")
            title = "<br>".join(title_parts)

            # 2. Construct Series Column (Legend)
            # Combine all series params into one string column "Series"
            # e.g. "2VL - 10% Nulls"
            slice_df = slice_df.copy()
            
            if len(series_params) > 1:
                # We have multiple dimensions (Asset + NullProb + ...)
                # Create a composite key
                def make_series_label(row):
                    parts = []
                    for sp in series_params:
                        val = row[sp]
                        # Beautify: If val is float, format it? 
                        # For now, simplistic str()
                        parts.append(str(val))
                    return " / ".join(parts)
                
                slice_df["_Series_"] = slice_df.apply(make_series_label, axis=1)
                color_col = "_Series_"
                symbol_col = "Asset" # Keep using Asset for symbol if present
            else:
                # Simple case: Only Asset varies
                slice_df["_Series_"] = slice_df[series_params[0]].astype(str)
                color_col = "_Series_"
                symbol_col = "_Series_"

            try:
                # 3. Plot
                scenario_df = slice_df
                scenario_df = scenario_df.sort_values(by=x_axis)
                
                fig = px.line(
                    scenario_df,
                    x=x_axis,
                    y="Duration",
                    color=color_col,
                    symbol=symbol_col if symbol_col in slice_df.columns else None,
                    markers=True,
                    log_y=True,
                    log_x=True if "Rows" in x_axis or "null" in x_axis.lower() else False,
                    title=title,
                    labels={x_axis: x_axis, "Duration": "Duration (s)", "_Series_": " / ".join(series_params)}
                )
                _append_figure(fig)
            except Exception as e:
                context.log.warning(f"Dynamic Plot Error ({system}): {e}")

    # -------------------------------------------------------------------------
    # 3. 3D Landscape (The "Bonus")
    # -------------------------------------------------------------------------
    if "null_probability" in matrix_params and "Rows" in matrix_params:
         try:
             fig_3d = px.scatter_3d(
                 pldf, 
                 x="Rows", 
                 y="null_probability", 
                 z="Duration", 
                 color="Engine",
                 symbol="Asset",
                 log_x=True,
                 log_z=True,
                 title="<b>3D Landscape</b>: Rows x Nulls x Duration",
                 height=800
             )
             _append_figure(fig_3d)
         except Exception as e:
             context.log.warning(f"3D Plot Error: {e}")

    # -------------------------------------------------------------------------
    # 4. SAVE (Side Effect)
    # -------------------------------------------------------------------------
    exp_dir = os.path.join(RESULTS_DIR, EXP_ID)
    os.makedirs(exp_dir, exist_ok=True)
    
    html_path = os.path.join(exp_dir, f"{EXP_ID}.html")
    csv_path = os.path.join(exp_dir, f"{EXP_ID}.csv")

    summary_df = df.to_pandas().sort_values(
        by=[c for c in ("Engine", "Asset", "Partition") if c in df.columns]
    )
    summary_table_html = summary_df.to_html(index=False, border=1, float_format="%.4f")

    with open(html_path, "w") as f:
        f.write("<!DOCTYPE html><html><head><meta charset='utf-8'>")
        f.write(
            "<style>body{font-family:system-ui,sans-serif;margin:24px;}"
            "table{border-collapse:collapse;font-size:13px;margin:16px 0;}"
            "th,td{padding:6px 10px;border:1px solid #d0d7de;text-align:left;max-width:360px;overflow-wrap:anywhere;}"
            "th{background:#f6f8fa;}</style></head><body>"
        )
        f.write(f"<h1>Benchmark: {EXP_ID}</h1>")
        f.write(f"<p>Generated at: {pd.Timestamp.now()}</p><hr>")
        f.write("<h2>Summary Table</h2>")
        f.write(summary_table_html)
        if figures_html:
            f.write("<hr>")
            f.write("<br><hr><br>".join(figures_html))
        f.write("</body></html>")

    # -------------------------------------------------------------------------
    # 5. WRITE CSV
    # -------------------------------------------------------------------------
    df.write_csv(csv_path)

    # -------------------------------------------------------------------------
    # 6. SCALING LAW (auto-analysis, sealed with the capsule)
    # Fit each engine's power-law exponent from the raw fragments. Written
    # before the coordinator seals the capsule, so the exponents are
    # tamper-protected alongside the timings. Absent for experiments without
    # a row-scaled matrix (e.g. TPC-H scale_factor) — that's expected.
    # -------------------------------------------------------------------------
    from ..utils.scaling import analyze_capsule
    scaling = analyze_capsule(RESULTS_DIR, EXP_ID)
    if scaling:
        with open(os.path.join(exp_dir, "scaling.json"), "w") as f:
            json.dump(scaling, f, indent=2)
        alphas = {e: r["alpha"] for e, r in scaling.items()}
        context.log.info(f"Scaling law (alpha per engine): {alphas}")

    return MaterializeResult(
        metadata={
            "dashboard_path": MetadataValue.path(html_path),
            "results_csv_path": MetadataValue.path(csv_path),
            "experiment_id": EXP_ID
        })