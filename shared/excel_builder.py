import os
import pandas as pd
from .schema import COLUMNS, META_COLUMNS, FULL_COLUMNS

def write_excel(df: pd.DataFrame, output_path: str, cost_summary: dict | None = None) -> None:
    """
    Write extracted DataFrame into the Excel file matching the client template structure.
    Also adds metadata and costing breakdown sheets if cost_summary is provided.
    """
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = ""

    export_cols = [c for c in COLUMNS if c in df.columns]
    
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        # Main Client Table (Sheet1)
        df[export_cols].to_excel(writer, sheet_name="Sheet1", index=False)
        
        # --- AUXILIARY SHEETS (COMMENTED OUT AS PER CLIENT REQUEST) ---
        # Uncomment any of the blocks below if the client requests these sheets in the future.

        # # Internal Audit Sheet
        # df[FULL_COLUMNS].to_excel(writer, sheet_name="All Products (With Meta)", index=False)

        # # Flagged Items Sheet
        # if "_needs_review" in df.columns:
        #     review_df = df[df["_needs_review"] == True]
        #     if not review_df.empty:
        #         review_df[FULL_COLUMNS].to_excel(writer, sheet_name="Needs Review", index=False)

        # # Costing Summary Sheet
        # if cost_summary:
        #     summary_data = cost_summary.get("summary", {})
        #     files_data = cost_summary.get("files", {})
        #     
        #     total_cost_val = summary_data.get("total_cost", 0.0)
        #     cost_metrics = [
        #         {"Metric": "Total Input Tokens", "Value": summary_data.get("total_input_tokens", 0)},
        #         {"Metric": "Total Output Tokens", "Value": summary_data.get("total_output_tokens", 0)},
        #         {"Metric": "Total Input Cost ($)", "Value": summary_data.get("total_input_cost", 0.0)},
        #         {"Metric": "Total Output Cost ($)", "Value": summary_data.get("total_output_cost", 0.0)},
        #         {"Metric": "Total Cost ($)", "Value": total_cost_val},
        #         {"Metric": "Formatted Total Cost", "Value": f"${float(total_cost_val):.4f}"},
        #     ]
        #     pd.DataFrame(cost_metrics).to_excel(writer, sheet_name="Costing Summary", index=False)

        #     if files_data:
        #         file_rows = []
        #         for fname, fmeta in files_data.items():
        #             f_cost = fmeta.get("total_cost", 0.0)
        #             file_rows.append({
        #                 "Filename": fname,
        #                 "Model Used": fmeta.get("model_used", ""),
        #                 "Input Tokens": fmeta.get("input_tokens", 0),
        #                 "Output Tokens": fmeta.get("output_tokens", 0),
        #                 "Total Cost ($)": f_cost,
        #                 "Formatted Cost": f"${float(f_cost):.4f}",
        #             })
        #         pd.DataFrame(file_rows).to_excel(writer, sheet_name="Cost Breakdown Per File", index=False)

        # Auto-adjust column widths
        for sheet_name in writer.sheets:
            ws = writer.sheets[sheet_name]
            for col_cells in ws.columns:
                length = max(
                    (len(str(c.value)) for c in col_cells if c.value is not None),
                    default=10,
                )
                ws.column_dimensions[col_cells[0].column_letter].width = min(
                    max(length + 2, 10), 45
                )
