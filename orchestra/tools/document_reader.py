"""Local document reader and path extractor for code, TXT, CSV, and PDFs."""

import csv
import io
import re
from pathlib import Path
from typing import Dict, Any, List
from pypdf import PdfReader

SUPPORTED_EXTENSIONS = {
    ".txt", ".md", ".py", ".js", ".ts", ".html", ".css", ".json",
    ".csv", ".pdf", ".yaml", ".yml", ".ini", ".toml", ".sh",
}


def extract_file_paths(text: str) -> List[str]:
    ext_pattern = "|".join(ext.replace(".", r"\.") for ext in SUPPORTED_EXTENSIONS)
    pattern = rf'(?:[a-zA-Z]:[\\/][^\s<>:|?*]*|[\w\-./\\]+)(?:{ext_pattern})\b'
    cleaned, seen = [], set()
    for m in re.findall(pattern, text, re.IGNORECASE):
        norm = m.replace("\\", "/").strip()
        if norm not in seen:
            seen.add(norm)
            cleaned.append(m)
    return cleaned


def read_local_file(filepath: Path) -> Dict[str, Any]:
    if not filepath.exists() or not filepath.is_file():
        return {"success": False, "error": f"File '{filepath.name}' not found."}
    ext = filepath.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        return {"success": False, "error": f"File type '{ext}' is not supported."}

    try:
        if ext == ".pdf":
            pages = [f"--- Page {i + 1} ---\n{txt}" for i, p in enumerate(PdfReader(filepath).pages) if (txt := p.extract_text())]
            return {"success": True, "type": "pdf", "filename": filepath.name, "content": "\n".join(pages).strip()}

        raw = filepath.read_text(encoding="utf-8", errors="ignore")
        if ext == ".csv":
            rows = list(csv.reader(io.StringIO(raw)))
            body = "\n".join("\t".join(r) for r in rows[:200])
            if len(rows) > 200:
                body += f"\n... [Truncated {len(rows) - 200} rows] ..."
            return {"success": True, "type": "csv", "filename": filepath.name, "content": body}

        max_chars = 100000
        body = f"{raw[:max_chars]}\n\n... [Truncated for length limit of {max_chars} chars] ..." if len(raw) > max_chars else raw
        return {"success": True, "type": "text", "filename": filepath.name, "content": body}
    except Exception as e:
        return {"success": False, "error": f"Error reading file: {e}"}


def _safe_is_file(filepath: Path) -> bool:
    try:
        return filepath.exists() and filepath.is_file()
    except OSError:
        return False


def gather_referenced_documents(prompt: str, base_dir: Path) -> List[Dict[str, Any]]:
    documents, home = [], Path.home()
    for path_str in extract_file_paths(prompt):
        fp = Path(path_str)
        if not fp.is_absolute():
            candidates = (base_dir / path_str, home / path_str, home / "Desktop" / path_str, home / "Documents" / path_str, home / "Downloads" / path_str)
            fp = next((p for p in candidates if _safe_is_file(p)), candidates[0])
        if _safe_is_file(fp):
            res = read_local_file(fp)
            if res["success"]:
                documents.append(res)
    return documents
