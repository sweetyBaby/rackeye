import os
import sys
import subprocess
import platform
from pathlib import Path
from typing import Optional, Dict

_IS_WIN = platform.system().lower().startswith("win")


def _norm_path(p: str) -> str:
    return os.path.abspath(p)


def _locate_playwright_browsers() -> Optional[str]:
    """Return bundled Playwright browsers path (supports frozen/non-frozen)."""
    candidates = []
    # packaged path when frozen
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "playwright-browsers")
    # alongside source
    candidates.append(Path(__file__).resolve().parent.parent / "playwright-browsers")
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return None


def _patch_playwright_no_window() -> None:
    """Ensure Playwright's driver/node does not spawn a console window on Windows."""
    if not _IS_WIN:
        return
    if getattr(subprocess, "_rackeye_pw_patched", False):
        return
    _OrigPopen = subprocess.Popen

    class _NoWindowPopen(_OrigPopen):  # type: ignore[misc]
        def __init__(self, *args, **kwargs):
            try:
                cmd = args[0] if args else kwargs.get("args")
                cmd_str = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
                if "playwright" in cmd_str or "node" in cmd_str:
                    kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
                    if kwargs.get("startupinfo") is None:
                        si = subprocess.STARTUPINFO()
                        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                        kwargs["startupinfo"] = si
            except Exception:
                pass
            super().__init__(*args, **kwargs)

    subprocess.Popen = _NoWindowPopen  # type: ignore[assignment]
    subprocess._rackeye_pw_patched = True  # type: ignore[attr-defined]


def _find_chromium_executable(browsers_path: Path) -> Optional[str]:
    """Find the bundled chromium executable under playwright-browsers."""
    candidates = []
    candidates += list(browsers_path.glob("chromium-*/*chrome.exe"))
    candidates += list(browsers_path.glob("chromium-*/*/*chrome.exe"))
    candidates += list(browsers_path.glob("chromium_headless_shell-*/*chrome-headless-shell.exe"))
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return None


def _ensure_playwright_browser() -> None:
    """Ensure Playwright Chromium browser is available (prefer bundled, never auto-download silently)."""
    try:
        # Import to check if package is available
        import playwright  # noqa: F401
    except Exception:
        raise
    _patch_playwright_no_window()
    # Point Playwright to bundled browser if present to avoid network/download
    bundled = _locate_playwright_browsers()
    if bundled:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = bundled
        os.environ["PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS"] = "1"

    # Try a quick launch to detect missing browser binaries
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
        exe_path = _find_chromium_executable(Path(bundled)) if bundled else None
        with sync_playwright() as p:
            launch_kwargs = {"headless": True}
            if exe_path:
                launch_kwargs["executable_path"] = exe_path
            browser = p.chromium.launch(**launch_kwargs)
            browser.close()
    except Exception:
        # If bundled path exists but browser fails to start, surface error; do not auto-download
        raise RuntimeError("Playwright browser not found; please ensure bundled binaries exist.")


def _export_with_playwright(html_path: str, pdf_path: Optional[str], png_path: Optional[str]) -> Dict[str, Optional[str]]:
    from playwright.sync_api import sync_playwright  # type: ignore

    out: Dict[str, Optional[str]] = {"pdf": None, "png": None}
    bundled = _locate_playwright_browsers()
    with sync_playwright() as p:
        exe_path = _find_chromium_executable(Path(bundled)) if bundled else None
        launch_kwargs = {
            "headless": True,
            "args": [
                "--disable-gpu",
                "--disable-software-rasterizer",
                "--disable-dev-shm-usage",
                "--disable-extensions",
                "--no-sandbox",
                "--no-first-run",
                "--disable-features=TranslateUI",
            ],
        }
        if exe_path:
            launch_kwargs["executable_path"] = exe_path
        browser = p.chromium.launch(**launch_kwargs)
        try:
            context = browser.new_context()
            page = context.new_page()
            # Windows-friendly file URL
            file_url = "file:///" + _norm_path(html_path).replace("\\", "/")
            page.goto(file_url)
            page.wait_for_load_state("networkidle")
            if png_path:
                # Full page long screenshot
                page.screenshot(path=_norm_path(png_path), full_page=True, type="png")
                out["png"] = _norm_path(png_path)
            if pdf_path:
                page.pdf(path=_norm_path(pdf_path), print_background=True, format="A4")
                out["pdf"] = _norm_path(pdf_path)
        finally:
            browser.close()
    return out


def _export_with_weasyprint(html_path: str, pdf_path: Optional[str]) -> Dict[str, Optional[str]]:
    from weasyprint import HTML  # type: ignore
    out: Dict[str, Optional[str]] = {"pdf": None, "png": None}
    if pdf_path:
        HTML(filename=_norm_path(html_path)).write_pdf(_norm_path(pdf_path))
        out["pdf"] = _norm_path(pdf_path)
    return out


def export_html(html_path: str, pdf_path: Optional[str] = None, png_path: Optional[str] = None) -> Dict[str, Optional[str]]:
    """
    Export the given HTML to PDF and/or a long PNG.

    Preference order:
    - Playwright (Chromium) for both PDF and PNG. Auto-installs browser if needed.
    - WeasyPrint for PDF as a fallback when only PDF is requested.

    Returns dict with keys 'pdf' and 'png' mapping to generated absolute paths or None.
    Never raises if HTML exists; best-effort with fallbacks.
    """
    html_path = _norm_path(html_path)
    if not os.path.isfile(html_path):
        raise FileNotFoundError(f"HTML not found: {html_path}")

    want_pdf = bool(pdf_path)
    want_png = bool(png_path)
    pdf_path = _norm_path(pdf_path) if pdf_path else None
    png_path = _norm_path(png_path) if png_path else None

    # Try Playwright first if any output is requested
    if want_pdf or want_png:
        try:
            import playwright  # noqa: F401
            _ensure_playwright_browser()
            return _export_with_playwright(html_path, pdf_path, png_path)
        except Exception as e:
            print(f"[WARN] Playwright export failed: {e}")

    # Fallback: try to at least produce PDF with WeasyPrint, even if PNG was requested
    pdf_result = None
    if want_pdf:
        try:
            from weasyprint import HTML  # noqa: F401
            r = _export_with_weasyprint(html_path, pdf_path)
            pdf_result = r.get("pdf")
        except Exception as e:
            print(f"[WARN] WeasyPrint export failed: {e}")

    return {"pdf": pdf_result, "png": None if want_png else None}
