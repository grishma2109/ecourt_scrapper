import requests
from bs4 import BeautifulSoup
from datetime import datetime
from pathlib import Path

BASE_URL = "https://services.ecourts.gov.in/ecourtindia_v6/"
HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "*/*",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "X-Requested-With": "XMLHttpRequest"
}

DOWNLOAD_DIR = Path("ecourts_downloads")
DOWNLOAD_DIR.mkdir(exist_ok=True)

def get_states():
    r = requests.get(BASE_URL + "?p=cause_list/", headers=HEADERS)
    soup = BeautifulSoup(r.text, "html.parser")
    options = soup.select("select[name=state_code] option")
    return [{"code": opt["value"], "name": opt.text.strip()} for opt in options if opt["value"]]

def get_districts(state_code):
    r = requests.post(BASE_URL + "ajax/get_district.php",
                      data={"state_code": state_code}, headers=HEADERS)
    soup = BeautifulSoup(r.text, "html.parser")
    options = soup.select("option")
    return [{"code": opt["value"], "name": opt.text.strip()} for opt in options if opt["value"]]

def get_court_complexes(district_code):
    r = requests.post(BASE_URL + "ajax/get_complex.php",
                      data={"district_code": district_code}, headers=HEADERS)
    soup = BeautifulSoup(r.text, "html.parser")
    options = soup.select("option")
    return [{"code": opt["value"], "name": opt.text.strip()} for opt in options if opt["value"]]

def get_courts(complex_code):
    r = requests.post(BASE_URL + "ajax/get_court.php",
                      data={"complex_code": complex_code}, headers=HEADERS)
    soup = BeautifulSoup(r.text, "html.parser")
    options = soup.select("option")
    return [{"code": opt["value"], "name": opt.text.strip()} for opt in options if opt["value"]]

def download_cause_list(state, district, complex_id, court, date):
    """Download PDFs and return file list + total cases"""
    date_obj = datetime.strptime(date, "%Y-%m-%d").strftime("%d-%m-%Y")
    payload = {
        "state_code": state,
        "dist_code": district,
        "complex_code": complex_id,
        "court_code": court or "",
        "cdate": date_obj
    }
    r = requests.post(BASE_URL + "ajax/get_causelist.php",
                      data=payload, headers=HEADERS)
    
    soup = BeautifulSoup(r.text, "html.parser")
    pdf_links = [a['href'] for a in soup.select("a[href$='.pdf']")]
    case_counts = [int(x.split(":")[1].strip()) for x in r.text.splitlines() if "Total Cases" in x]
    total_cases = sum(case_counts) if case_counts else 0

    downloaded_files = []
    for link in pdf_links:
        full_url = link if link.startswith("http") else BASE_URL + link.lstrip("/")
        fname = Path(full_url).name
        dest = DOWNLOAD_DIR / fname
        pdf = requests.get(full_url, stream=True)
        with open(dest, "wb") as f:
            for chunk in pdf.iter_content(8192):
                f.write(chunk)
        downloaded_files.append(fname)

    return {"files": downloaded_files, "case_count": total_cases}
