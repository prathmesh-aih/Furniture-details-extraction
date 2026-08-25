import os
import time
import json
import tempfile
import requests
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from shared.pipeline import run_pipeline
from shared.excel_builder import write_excel
from shared.pdf_utils import get_pdf_page_count

load_dotenv()
st.set_page_config(page_title="Furniture Catalog Extraction (Mizuho Architecture)", layout="wide")

st.title("Furniture Catalog PDF → Excel Extractor")
st.caption("Production Microservices Architecture (API Gateway + Round-Robin Scheduler + Worker Pool + Streamlit UI)")

API_GATEWAY_URL = os.getenv("API_GATEWAY_URL", "http://api_gateway:8000")
AZURE_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT", "")
AZURE_API_KEY = os.getenv("AZURE_OPENAI_API_KEY", "")
AZURE_DEPLOYMENT = os.getenv("AZURE_OPENAI_DEPLOYMENT", "")

azure_configured = bool(AZURE_ENDPOINT and AZURE_API_KEY)

with st.sidebar:
    st.header("System Settings")
    if azure_configured:
        st.success(f"Azure OpenAI Connected\nDeployment: `{AZURE_DEPLOYMENT}`")
    else:
        st.error("Azure OpenAI credentials missing in `.env`.")

    dpi = st.slider("Render DPI", 100, 300, 150, step=25)
    
    st.divider()
    st.subheader("Scope Selector")
    st.caption("Leave fields blank to extract the **entire PDF catalog**.")
    page_start = st.text_input("Page Start", value="", placeholder="e.g. 1")
    page_end = st.text_input("Page End", value="", placeholder="e.g. 10")

uploaded = st.file_uploader("Upload catalog PDF", type=["pdf"])

if uploaded is not None:
    st.success(f"Loaded: {uploaded.name} ({uploaded.size / 1024:.0f} KB)")
    
    col_a, col_b = st.columns(2)
    with col_a:
        run_queued = st.button("Submit to Worker Queue (Round-Robin)", type="primary", disabled=not azure_configured)
    with col_b:
        run_direct = st.button("Run Direct Processing (Local)", disabled=not azure_configured)

    if run_queued:
        with st.spinner("Submitting job to API Gateway queue..."):
            try:
                files = {"file": (uploaded.name, uploaded.getvalue(), "application/pdf")}
                data = {
                    "user_id": "streamlit_ui",
                    "page_start": page_start.strip(),
                    "page_end": page_end.strip(),
                }
                resp = requests.post(f"{API_GATEWAY_URL}/api/v1/extract", files=files, data=data, timeout=10)
                if resp.status_code == 200:
                    res_json = resp.json()
                    st.session_state["active_job_id"] = res_json["job_id"]
                    st.session_state["job_finished"] = False
                    st.success(f"Job enqueued successfully! Job ID: `{res_json['job_id']}`")
                else:
                    st.error(f"API Error: {resp.text}")
            except Exception as exc:
                st.error(f"Could not connect to API Gateway at `{API_GATEWAY_URL}`: {exc}")

    if run_direct:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(uploaded.getvalue())
            tmp_path = tmp.name

        total_pages = get_pdf_page_count(tmp_path)
        st.info(f"Total PDF pages: {total_pages}")
        
        try:
            page_range = range(int(page_start), int(page_end) + 1) if (page_start and page_end) else None
        except ValueError:
            page_range = None

        progress_bar = st.progress(0.0)
        status = st.empty()
        token_status = st.empty()
        start_time = time.time()

        def _progress(idx, total, page, usage, p_in=0, p_out=0):
            progress_bar.progress(idx / total)
            status.text(f"Processing page {page.page_number} ({idx}/{total}) — {time.time() - start_time:.0f}s elapsed")
            token_status.text(f"Tokens — Input: {usage.input_tokens:,} | Output: {usage.output_tokens:,} | Total: {usage.total_tokens:,}")

        with st.spinner("Executing extraction engine..."):
            df, usage = run_pipeline(
                pdf_path=tmp_path,
                dpi=dpi,
                page_range=page_range,
                progress_callback=_progress,
            )

        os.unlink(tmp_path)
        st.session_state["result_df"] = df
        st.session_state["token_usage"] = usage

# Auto-polling & Download Section for Worker Queue Tasks
if "active_job_id" in st.session_state:
    job_id = st.session_state["active_job_id"]
    st.divider()
    st.subheader(f"Active Job Tracker — ID: `{job_id}`")
    
    try:
        status_resp = requests.get(f"{API_GATEWAY_URL}/api/v1/jobs/{job_id}/status", timeout=5)
        if status_resp.status_code == 200:
            status_info = status_resp.json()
            curr_status = status_info.get("status", "QUEUED")
            progress_str = status_info.get("progress", "0%")
            
            # Metric Columns
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Status", curr_status)
            m2.metric("Progress", progress_str)
            m3.metric("Tokens Used", f"{int(status_info.get('tokens_used', 0)):,}" if status_info.get('tokens_used') else "0")
            m4.metric("Estimated Cost", status_info.get("total_cost", "$0.0000"))
            
            if curr_status in ["QUEUED", "PROCESSING"]:
                st.info(f"⏳ Processing in progress ({progress_str}). Page {status_info.get('current_page', 0)} / {status_info.get('total_pages', 0)}. Terminal is logging timing and progress.")
                time.sleep(2)
                st.rerun()
                
            elif curr_status == "COMPLETED":
                st.success(f"🎉 Job Completed! Total Duration: {status_info.get('duration_formatted', 'N/A')} | Total Extracted Rows: {status_info.get('total_rows', 0)}")
                
                # Fetch Excel file content directly for single-click download
                file_url = f"{API_GATEWAY_URL}/api/v1/jobs/{job_id}/download"
                excel_bytes = None
                try:
                    dl_resp = requests.get(file_url, timeout=10)
                    if dl_resp.status_code == 200:
                        excel_bytes = dl_resp.content
                except Exception:
                    pass
                
                if excel_bytes:
                    st.download_button(
                        label="📥 Download Extracted Excel Spreadsheet",
                        data=excel_bytes,
                        file_name=f"extracted_{job_id}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        type="primary",
                    )
                else:
                    st.markdown(f"[📥 **Click to Download Excel File**]({file_url})")

                # Show Costing Summary JSON details
                cost_sum_raw = status_info.get("cost_summary")
                if cost_sum_raw:
                    try:
                        cost_dict = json.loads(cost_sum_raw) if isinstance(cost_sum_raw, str) else cost_sum_raw
                        with st.expander("💰 View Detailed Costing & Token Breakdown"):
                            st.json(cost_dict)
                    except Exception:
                        pass

        else:
            st.warning("Job status pending initialization...")
    except Exception as e:
        st.caption(f"Polling connection note: {e}")

if "result_df" in st.session_state:
    df = st.session_state["result_df"]
    st.divider()
    n_products = len(df)
    n_review = int(df["_needs_review"].sum()) if "_needs_review" in df else 0
    col1, col2, col3 = st.columns(3)
    col1.metric("Rows Extracted", n_products)
    col2.metric("Flagged for Review", n_review)
    col3.metric("Pages Processed", df["_source_page"].nunique() if n_products else 0)

    tab1, tab2 = st.tabs(["All Extracted Products", "Needs Review"])
    with tab1:
        st.dataframe(df, use_container_width=True, height=500)
    with tab2:
        review_df = df[df["_needs_review"] == True] if n_products else df
        st.dataframe(review_df, use_container_width=True, height=400)

    out_path = os.path.join(tempfile.gettempdir(), "extracted_pricelist.xlsx")
    write_excel(df, out_path)
    with open(out_path, "rb") as f:
        st.download_button(
            "Download Excel (Client Template Format)",
            data=f.read(),
            file_name="extracted_pricelist.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
