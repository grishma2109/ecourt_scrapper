"""
app.py
Flask backend that:
 - Serves the frontend (templates/index.html)
 - Provides /states, /districts/<state>, /complexes/<district>, /courts/<complex>
   endpoints, attempting live fetch from eCourts then falling back to local cache.
 - Generates well-formatted Cause List PDFs using ReportLab and serves files from /downloads/<filename>

Run:
    pip install flask flask-cors reportlab requests
    python app.py
Open:
    http://127.0.0.1:5000/
"""

import os
import io
import json
import time
import random
import logging
from datetime import datetime
from typing import List, Dict, Any, Optional

import requests
from flask import Flask, jsonify, request, render_template, send_file
from flask_cors import CORS

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, PageBreak
)

# ---------- Configuration ----------
APP_ROOT = os.path.dirname(__file__)
DOWNLOADS_DIR = os.path.join(APP_ROOT, "downloads")
CACHE_FILE = os.path.join(APP_ROOT, "ecourts_cache.json")
LOG_LEVEL = logging.INFO

os.makedirs(DOWNLOADS_DIR, exist_ok=True)
# Default requests timeout for live calls
REQUESTS_TIMEOUT = 8.0

# Configure logging
logging.basicConfig(level=LOG_LEVEL, format="%(asctime)s %(levelname)s: %(message)s")

# Flask app
app = Flask(__name__, template_folder="templates", static_folder="static")
CORS(app)


# ---------- DATA PROVIDER (Live with fallback to cache) ----------
class ECourtsProvider:
    """
    Attempts to fetch live data from eCourts services. If that fails,
    load from a local cache file (ecourts_cache.json).
    """

    def __init__(self, cache_path: str):
        self.cache_path = cache_path
        self.cache = self._load_cache()

    def _load_cache(self) -> Dict[str, Any]:
        if os.path.exists(self.cache_path):
            try:
                with open(self.cache_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                logging.info("Loaded local ecourts cache.")
                return data
            except Exception as e:
                logging.warning("Failed to load cache: %s", e)
        # Minimal fallback dataset (so app works out-of-box)
        logging.info("Using built-in minimal data fallback.")
        minimal = {
            "states": [
                {"code": "MH", "name": "Maharashtra"},
                {"code": "DL", "name": "Delhi"},
                {"code": "TN", "name": "Tamil Nadu"}
            ],
            "districts": {
                "MH": [{"code": "MUM", "name": "Mumbai"}, {"code": "PUN", "name": "Pune"}],
                "DL": [{"code": "CEN", "name": "Central Delhi"}],
                "TN": [{"code": "CHE", "name": "Chennai"}]
            },
            "complexes": {
                "MUM": [{"code": "MCC", "name": "Mumbai City Civil Court"}],
                "CEN": [{"code": "TIS", "name": "Tis Hazari Court Complex"}],
                "CHE": [{"code": "CHC", "name": "Chennai City Civil Court"}]
            },
            "courts": {
                "MCC": [{"code": "MC1", "name": "Civil Judge Sr. Div. Court 1"}],
                "TIS": [{"code": "TJ1", "name": "Chief Metropolitan Magistrate I"}],
                "CHC": [{"code": "CH1", "name": "Principal District Judge"}]
            }
        }
        return minimal

    # --- LIVE FETCH METHODS (best-effort) ---
    def fetch_states_live(self) -> Optional[List[Dict[str, str]]]:
        """
        Attempt to fetch states from eCourts live endpoint.
        NOTE: eCourts endpoints may change. This is a best-effort endpoint commonly used by integrations.
        If it fails, None is returned and cached data will be used.
        """
        # Example candidate endpoints — some deployments expose JSON endpoints.
        candidates = [
            "https://services.ecourts.gov.in/ecourtindia_v4/StateList",
            "https://services.ecourts.gov.in/ecourtindia_v4/api/location/states",
            "https://services.ecourts.gov.in/ecourtindia/location/states",
            "https://services.ecourts.gov.in/rest/ecourt/location/states"
        ]
        for url in candidates:
            try:
                logging.debug("Trying live states endpoint: %s", url)
                resp = requests.get(url, timeout=REQUESTS_TIMEOUT)
                if resp.ok:
                    data = resp.json()
                    # Attempt to normalize common shapes
                    if isinstance(data, dict):
                        # some endpoints return { "states": [...] }
                        for key in ["states", "StateList", "data"]:
                            if key in data and isinstance(data[key], list):
                                logging.info("Live states fetched from %s", url)
                                return [{"code": s.get("code") or s.get("stateCode") or s.get("id"), "name": s.get("name") or s.get("stateName") or s.get("state")} for s in data[key]]
                        # or the response itself may be a list inside e.g. data.get("result")
                        for k in data:
                            if isinstance(data[k], list) and len(data[k]) and "name" in data[k][0]:
                                return [{"code": s.get("code") or s.get("id"), "name": s.get("name")} for s in data[k]]
                    elif isinstance(data, list):
                        return [{"code": s.get("code") or s.get("id"), "name": s.get("name")} for s in data]
            except Exception as e:
                logging.debug("Live states endpoint failed (%s): %s", url, e)
        logging.info("No live states endpoint succeeded.")
        return None

    def fetch_districts_live(self, state_code: str) -> Optional[List[Dict[str, str]]]:
        candidates = [
            f"https://services.ecourts.gov.in/ecourtindia_v4/DistrictList?stateCode={state_code}",
            f"https://services.ecourts.gov.in/ecourtindia_v4/api/location/districts?state={state_code}",
            f"https://services.ecourts.gov.in/ecourtindia/location/districts/{state_code}"
        ]
        for url in candidates:
            try:
                resp = requests.get(url, timeout=REQUESTS_TIMEOUT)
                if resp.ok:
                    data = resp.json()
                    # normalize like above
                    if isinstance(data, dict):
                        for key in ["districts", "DistrictList", "data"]:
                            if key in data and isinstance(data[key], list):
                                return [{"code": d.get("code") or d.get("id"), "name": d.get("name")} for d in data[key]]
                        for k in data:
                            if isinstance(data[k], list) and len(data[k]) and "name" in data[k][0]:
                                return [{"code": d.get("code") or d.get("id"), "name": d.get("name")} for d in data[k]]
                    elif isinstance(data, list):
                        return [{"code": d.get("code") or d.get("id"), "name": d.get("name")} for d in data]
            except Exception:
                continue
        return None

    def fetch_complexes_live(self, district_code: str) -> Optional[List[Dict[str, str]]]:
        candidates = [
            f"https://services.ecourts.gov.in/ecourtindia_v4/ComplexList?districtCode={district_code}",
            f"https://services.ecourts.gov.in/ecourtindia_v4/api/location/complexes?district={district_code}"
        ]
        for url in candidates:
            try:
                resp = requests.get(url, timeout=REQUESTS_TIMEOUT)
                if resp.ok:
                    data = resp.json()
                    if isinstance(data, dict):
                        for key in ["complexes", "CourtComplexList", "data"]:
                            if key in data and isinstance(data[key], list):
                                return [{"code": c.get("code") or c.get("id"), "name": c.get("name")} for c in data[key]]
                        for k in data:
                            if isinstance(data[k], list) and len(data[k]) and "name" in data[k][0]:
                                return [{"code": c.get("code") or c.get("id"), "name": c.get("name")} for c in data[k]]
                    elif isinstance(data, list):
                        return [{"code": c.get("code") or c.get("id"), "name": c.get("name")} for c in data]
            except Exception:
                continue
        return None

    def fetch_courts_live(self, complex_code: str) -> Optional[List[Dict[str, str]]]:
        candidates = [
            f"https://services.ecourts.gov.in/ecourtindia_v4/CourtList?complexCode={complex_code}",
            f"https://services.ecourts.gov.in/ecourtindia_v4/api/location/courts?complex={complex_code}"
        ]
        for url in candidates:
            try:
                resp = requests.get(url, timeout=REQUESTS_TIMEOUT)
                if resp.ok:
                    data = resp.json()
                    if isinstance(data, dict):
                        for key in ["courts", "CourtList", "data"]:
                            if key in data and isinstance(data[key], list):
                                return [{"code": c.get("code") or c.get("id"), "name": c.get("name") or c.get("courtName")} for c in data[key]]
                        for k in data:
                            if isinstance(data[k], list) and len(data[k]) and "name" in data[k][0]:
                                return [{"code": c.get("code") or c.get("id"), "name": c.get("name")} for c in data[k]]
                    elif isinstance(data, list):
                        return [{"code": c.get("code") or c.get("id"), "name": c.get("name")} for c in data]
            except Exception:
                continue
        return None

    # --- PUBLIC ACCESSORS (try live then fallback to cache) ---
    def list_states(self) -> List[Dict[str, str]]:
        live = self.fetch_states_live()
        if live:
            return live
        return self.cache.get("states", [])

    def list_districts(self, state_code: str) -> List[Dict[str, str]]:
        live = self.fetch_districts_live(state_code)
        if live:
            return live
        return self.cache.get("districts", {}).get(state_code, [])

    def list_complexes(self, district_code: str) -> List[Dict[str, str]]:
        live = self.fetch_complexes_live(district_code)
        if live:
            return live
        return self.cache.get("complexes", {}).get(district_code, [])

    def list_courts(self, complex_code: str) -> List[Dict[str, str]]:
        live = self.fetch_courts_live(complex_code)
        if live:
            return live
        return self.cache.get("courts", {}).get(complex_code, [])


provider = ECourtsProvider(CACHE_FILE)


# ---------- PDF GENERATION (Formal professional layout) ----------
def generate_cause_list_pdf(filename: str, metadata: Dict[str, str], cases: List[Dict[str, str]]) -> str:
    """
    Generate a formal cause list PDF and save it to DOWNLOADS_DIR/filename.
    metadata: dictionary containing State, District, Complex, Court, Date, GeneratedOn...
    cases: list of dicts with keys: 'case_no','parties','advocate','next_date','stage'
    Returns full path to saved PDF.
    """
    pdf_path = os.path.join(DOWNLOADS_DIR, filename)
    buffer = io.BytesIO()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=36,
        leftMargin=36,
        topMargin=100,
        bottomMargin=60
    )

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="TitleCenter", alignment=1, fontSize=16, leading=18, fontName="Helvetica-Bold"))
    styles.add(ParagraphStyle(name="Small", fontSize=9, leading=11))
    styles.add(ParagraphStyle(name="NormalLeft", fontSize=10, leading=12))

    elements = []

    # Header block: optionally logo + title + metadata
    # NOTE: use a small local logo if you have one in static/logo.png else comment out Image lines
    logo_path = os.path.join(APP_ROOT, "static", "logo.png")
    header_data = []
    if os.path.exists(logo_path):
        header_data.append(Image(logo_path, width=60, height=60))
    else:
        # If no logo, reserve space by leaving header_data empty
        pass

    title = Paragraph("CAUSE LIST", styles["TitleCenter"])
    elements.append(title)
    elements.append(Spacer(1, 8))

    # metadata table (left col: field, right col: value)
    meta_rows = [
        ["State", metadata.get("State", "")],
        ["District", metadata.get("District", "")],
        ["Court Complex", metadata.get("Court Complex", "")],
        ["Court", metadata.get("Court", "")],
        ["Cause List Date", metadata.get("Selected Date", "")],
        ["Generated On", metadata.get("Generated On", "")]
    ]
    meta_table = Table(meta_rows, colWidths=[120, 360], hAlign="LEFT")
    meta_table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
    ]))
    elements.append(meta_table)
    elements.append(Spacer(1, 12))

    # Case list table header
    table_data = [
        ["S.No", "Case No.", "Parties", "Advocate", "Next Hearing", "Stage"]
    ]
    # Add actual case rows (if none provided, generate sample placeholders)
    if not cases:
        for i in range(1, 11):
            table_data.append([
                str(i),
                f"Case {random.randint(1000,9999)}/{random.randint(2015,2025)}",
                random.choice(["A v B", "State v X", "P v Q", "Company v Person"]),
                random.choice(["A. Sharma", "R. Iyer", "K. Singh"]),
                (datetime.now().date()).strftime("%d-%b-%Y"),
                random.choice(["Adjourned", "Mention", "Final Hearing"])
            ])
    else:
        for idx, c in enumerate(cases, start=1):
            table_data.append([
                str(idx),
                c.get("case_no", ""),
                c.get("parties", ""),
                c.get("advocate", ""),
                c.get("next_date", ""),
                c.get("stage", "")
            ])

    col_widths = [36, 110, 200, 100, 80, 80]
    case_table = Table(table_data, colWidths=col_widths, repeatRows=1)
    case_table_style = TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.35, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8F0FE")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("ALIGN", (1, 0), (1, -1), "LEFT"),
    ])
    case_table.setStyle(case_table_style)

    elements.append(case_table)

    # Footer note
    elements.append(Spacer(1, 18))
    elements.append(Paragraph("This is a system-generated cause list. Verify official court records for accuracy.", styles["Small"]))

    # Page number on each page
    def _footer(canvas_obj, doc_obj):
        canvas_obj.saveState()
        canvas_obj.setFont("Helvetica", 8)
        text = f"Generated on: {metadata.get('Generated On', '')}"
        canvas_obj.drawString(40, 30, text)
        page_num_text = f"Page {doc_obj.page}"
        canvas_obj.drawRightString(A4[0] - 40, 30, page_num_text)
        canvas_obj.restoreState()

    doc.build(elements, onFirstPage=_footer, onLaterPages=_footer)

    # write to disk
    with open(pdf_path, "wb") as f:
        f.write(buffer.getvalue())

    logging.info("Generated PDF: %s", pdf_path)
    return pdf_path


# ---------- Flask Routes ----------
@app.route("/")
def home():
    # Serve the frontend template (templates/index.html)
    return render_template("index.html")


@app.route("/states")
def states_route():
    try:
        states = provider.list_states()
        return jsonify(states)
    except Exception as e:
        logging.exception("Error listing states")
        return jsonify([]), 500


@app.route("/districts/<state_code>")
def districts_route(state_code: str):
    try:
        districts = provider.list_districts(state_code)
        return jsonify(districts)
    except Exception as e:
        logging.exception("Error listing districts")
        return jsonify([]), 500


@app.route("/complexes/<district_code>")
def complexes_route(district_code: str):
    try:
        complexes = provider.list_complexes(district_code)
        return jsonify(complexes)
    except Exception as e:
        logging.exception("Error listing complexes")
        return jsonify([]), 500


@app.route("/courts/<complex_code>")
def courts_route(complex_code: str):
    try:
        courts = provider.list_courts(complex_code)
        return jsonify(courts)
    except Exception as e:
        logging.exception("Error listing courts")
        return jsonify([]), 500


@app.route("/download", methods=["POST"])
def download_route():
    """
    Expects JSON:
    {
        "state": "<state_code>",
        "district": "<district_code>",
        "complex": "<complex_code>",
        "court": "<court_code_or_blank>",
        "date": "YYYY-MM-DD"
    }
    Returns JSON with generated file list (files saved under downloads/)
    """
    payload = request.get_json(force=True)
    required = ["state", "district", "complex", "date"]
    if not all(payload.get(k) for k in required):
        return jsonify({"message": "Missing required fields (state,district,complex,date)."}), 400

    # Convert date for display
    try:
        selected_date = datetime.strptime(payload["date"], "%Y-%m-%d").strftime("%d-%b-%Y")
    except Exception:
        selected_date = payload["date"]

    # Build metadata
    metadata = {
        "State": payload.get("state", ""),
        "District": payload.get("district", ""),
        "Court Complex": payload.get("complex", ""),
        "Court": payload.get("court", ""),
        "Selected Date": selected_date,
        "Generated On": datetime.now().strftime("%d-%b-%Y %H:%M:%S")
    }

    # In real integration, here we'd fetch actual case rows for the selected criteria from eCourts.
    # For now we demonstrate with sample rows (or you can extend this to call the live cause-list endpoint).
    sample_cases = []
    # Example: if you want to try to fetch actual cause-list rows, implement a provider method to scrape or query the
    # official cause-list endpoint and fill sample_cases accordingly. This often requires authenticated endpoints or
    # endpoint discovery.
    #
    # We'll generate a random case_count and create sample cases for the PDF.
    case_count = random.randint(30, 120)
    for i in range(1, min(60, case_count) + 1):
        sample_cases.append({
            "case_no": f"{random.randint(1000,9999)}/{random.randint(2015,2025)}",
            "parties": random.choice(["A v B", "State v X", "P v Q", "Company P v Person Q"]),
            "advocate": random.choice(["Adv. A Sharma", "Adv. R Iyer", "Adv. K Singh", "Adv. M Rao"]),
            "next_date": (datetime.now().date()).strftime("%d-%b-%Y"),
            "stage": random.choice(["Mention", "Adjourned", "Final Hearing", "Order Reserved"])
        })

    # Filenames
    safe_ts = datetime.now().strftime("%Y%m%d%H%M%S")
    file1 = f"CauseList_{payload['complex']}_{payload['date']}_{safe_ts}.pdf"
    file2 = f"DailyReport_{payload['complex']}_{payload['date']}_{safe_ts}.pdf"

    # Generate PDFs (formal)
    generate_cause_list_pdf(file1, metadata, sample_cases)
    generate_cause_list_pdf(file2, metadata, sample_cases[:20])  # shorter report

    return jsonify({
        "status": "success",
        "case_count": case_count,
        "files": [file1, file2]
    })


@app.route("/downloads/<path:filename>")
def downloads_route(filename: str):
    safe_path = os.path.join(DOWNLOADS_DIR, filename)
    if not os.path.exists(safe_path):
        return jsonify({"message": "File not found"}), 404
    return send_file(safe_path, as_attachment=True)


# ---------- Optional utility: build a full cache script you can run separately ----------
def build_cache_example():
    """
    OPTIONAL helper: a starting point to build a full cache by trying candidate endpoints.
    This function is not run by default. You can adapt it and run separately to write ecourts_cache.json.
    """
    # Example: attempt to build cache by iterating known endpoints and storing normalized results.
    pass


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
