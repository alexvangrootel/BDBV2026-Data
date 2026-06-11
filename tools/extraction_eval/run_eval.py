"""Model-agnostic eval runner: INSP sitrep PDF -> tidy CSV rows.

Modes:
  --mode single   (default) one multimodal request per sitrep: report date,
                  prior CSV state, pdftotext layer when extractable, and all
                  page images at --dpi (150 default).
  --mode agentic  tool loop (Anthropic adapter only). The conversation starts
                  with the text layer + low-res page thumbnails; the model
                  pulls detail on demand via tools:
                    get_page(page, dpi)        full page render (<=300 dpi)
                    zoom(page, x0,y0,x1,y1)    region crop at 300 dpi
                    check_prior(nom, metric)   prior-state lookup for
                                               carry-forward verification

  --self-consistency N   N independent runs per sitrep; cell-wise majority
                  vote on (metric, canonical nom); disagreements.csv lists
                  cells where votes split.

Adapters: anthropic (default, ambient OAuth), gemini (GOOGLE_API_KEY /
GEMINI_API_KEY / Vertex ADC), mock (replays eval/mock fixtures).

Outputs under results/<run>/:
  sitrep_NNN_raw.md            full model output (per vote run: _runK_raw.md)
  sitrep_NNN_pred.csv          parsed (or majority-voted) CSV
  sitrep_NNN_decision_log.md   decision-log section (first run when voting)
  sitrep_NNN_disagreements.csv vote splits (only with --self-consistency > 1)
  run_meta.json                usage tokens, cost, latency per sitrep

Usage:
  python -m tools.extraction_eval.run_eval --sitreps 1,8 --out results/smoke
  python -m tools.extraction_eval.run_eval --sitreps 8 --mode agentic --out results/agentic8
  python -m tools.extraction_eval.run_eval --sitreps 8 --self-consistency 3 --out results/sc3
"""

from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

from tools.extraction_eval import config as C


# ---------------------------------------------------------------------------
# Input assembly
# ---------------------------------------------------------------------------

def load_manifest() -> dict[int, dict]:
    data = json.loads(C.MANIFEST_PATH.read_text(encoding="utf-8"))
    return {int(k): v for k, v in data.items()}


def prior_state_rows(report_date: dt.date) -> list[tuple[str, str, str, str]]:
    """All gold rows dated < report_date (and always <= holdout cutoff)."""
    rows = []
    for f in sorted(C.PROCESSED_DIR.glob("insp_sitrep__*__daily.csv")):
        metric = re.fullmatch(r"insp_sitrep__(.+)__daily\.csv", f.name).group(1)
        with open(f, newline="", encoding="utf-8") as fh:
            reader = csv.reader(fh)
            next(reader)
            for r in reader:
                if len(r) < 3:
                    continue
                try:
                    d = dt.date.fromisoformat(r[1].strip())
                except ValueError:
                    continue
                if d < report_date and d <= C.HOLDOUT_AFTER_DATE:
                    rows.append((metric, r[0].strip(), r[1].strip(), r[2].strip()))
    return rows


def prior_state_csv(report_date: dt.date) -> str:
    lines = ["metric,nom,date,value"]
    lines += [",".join(r) for r in prior_state_rows(report_date)]
    return "\n".join(lines)


def rasterize_all(pdf: Path, dpi: int, outdir: Path) -> list[Path]:
    prefix = outdir / pdf.stem
    subprocess.run(
        ["pdftoppm", "-r", str(dpi), "-png", str(pdf), str(prefix)],
        check=True, capture_output=True,
    )
    return sorted(outdir.glob(f"{pdf.stem}-*.png"))


def render_page(pdf: Path, page: int, dpi: int) -> bytes:
    """Render a single 1-based page to PNG bytes."""
    with tempfile.TemporaryDirectory() as td:
        prefix = Path(td) / "p"
        subprocess.run(
            ["pdftoppm", "-r", str(dpi), "-f", str(page), "-l", str(page),
             "-png", str(pdf), str(prefix)],
            check=True, capture_output=True,
        )
        outs = sorted(Path(td).glob("p-*.png"))
        if not outs:
            raise ValueError(f"page {page} out of range")
        return outs[0].read_bytes()


def plumber_tables_text(pdf: Path) -> str:
    """Serialize every table pdfplumber finds, one pipe-separated row per line."""
    import pdfplumber
    out = []
    with pdfplumber.open(pdf) as doc:
        for pi, page in enumerate(doc.pages, 1):
            for ti, table in enumerate(page.extract_tables(), 1):
                out.append(f"### page {pi}, table {ti}")
                for row in table:
                    out.append(" | ".join(
                        "" if c is None else str(c).replace("\n", " ").strip()
                        for c in row))
                out.append("")
    return "\n".join(out) if out else "(pdfplumber found no tables)"


def img_block(png_bytes: bytes) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.standard_b64encode(png_bytes).decode(),
        },
    }


def build_user_content(n: int, info: dict, dpi: int, input_mode: str = "hybrid",
                       agentic: bool = False) -> list[dict]:
    """Initial user message.

    input_mode (single-shot only; agentic always uses text + thumbnails):
      text    pdftotext -layout only, no images
      pixels  page images only, no text layer
      hybrid  both (default)
      native  the raw PDF as a `document` content block (provider-side
              text+raster extraction)
    """
    pdf = C.pdf_path(n)
    report_date = dt.date.fromisoformat(info["report_date"])
    parts: list[dict] = []

    intro = (
        f"Digitise SitRep MVE {n:03d}/2026. Report date to use on every row: "
        f"{report_date.isoformat()}.\n\n"
        "Current state of the processed CSVs BEFORE this sitrep (tidy "
        "metric,nom,date,value; use it for carry-forward and to know which "
        "zones are already tracked):\n\n"
        "```csv\n" + prior_state_csv(report_date) + "\n```\n"
    )
    parts.append({"type": "text", "text": intro})

    if input_mode == "code" and not agentic:
        # Programmatic-parsing mode (born-digital PDFs only): pdfplumber
        # table structures + the pdftotext layout layer. The model does only
        # the protocol-judgment step -- no pixels, charts out of scope.
        if not info["text_extractable"]:
            raise SystemExit(
                "--input-mode code requires a born-digital (text-extractable) "
                "PDF; this sitrep is a pure scan.")
        text = subprocess.run(
            ["pdftotext", "-layout", str(pdf), "-"],
            check=True, capture_output=True, text=True,
        ).stdout
        parts.append({"type": "text", "text":
                      "Programmatically parsed tables (pdfplumber; cells "
                      "separated by ' | '):\n\n" + plumber_tables_text(pdf)})
        parts.append({"type": "text", "text":
                      "Raw text layer (pdftotext -layout), for the banner "
                      "and any content outside detected tables:\n\n" + text})
        parts.append({"type": "text", "text": (
            "No page images are provided in this mode: your job is ONLY the "
            "protocol-judgment layer — map the parsed tables to the metric "
            "vocabulary, apply carry-forward/ND rules against the prior "
            "state, and flag anomalies. Chart-only content is out of scope. "
            "Now produce Section 1 (fenced csv block) and Section 2 "
            "(## Decision log) exactly per the output format."
        )})
        return parts

    if input_mode == "native" and not agentic:
        parts.append({
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": base64.standard_b64encode(pdf.read_bytes()).decode(),
            },
        })
        parts.append({"type": "text", "text":
                      "Now produce Section 1 (fenced csv block) and Section 2 "
                      "(## Decision log) exactly per the output format."})
        return parts

    send_text = agentic or input_mode in ("text", "hybrid")
    send_images = agentic or input_mode in ("pixels", "hybrid")

    if send_text:
        if info["text_extractable"]:
            text = subprocess.run(
                ["pdftotext", "-layout", str(pdf), "-"],
                check=True, capture_output=True, text=True,
            ).stdout
            parts.append({"type": "text", "text":
                          "Extracted PDF text (pdftotext -layout):\n\n" + text})
        else:
            parts.append({"type": "text", "text":
                          "This sitrep PDF is a pure scan: pdftotext yields "
                          "no usable text."
                          + ("" if send_images else
                             " No page images are provided in this input "
                             "mode; digitise what you can and state the "
                             "limitation in your decision log.")})

    if send_images:
        image_dpi = C.AGENTIC_THUMB_DPI if agentic else dpi
        with tempfile.TemporaryDirectory() as td:
            for i, png in enumerate(rasterize_all(pdf, image_dpi, Path(td)), 1):
                label = (f"Page {i} (LOW-RES THUMBNAIL — use get_page/zoom for "
                         f"readable detail):" if agentic else f"Page {i}:")
                parts.append({"type": "text", "text": label})
                parts.append(img_block(png.read_bytes()))

    if agentic:
        parts.append({"type": "text", "text": (
            "Work through the document with your tools: call get_page for a "
            "readable render of each page that carries data, zoom into dense "
            "table regions you cannot read confidently, and check_prior to "
            "verify carry-forward values before writing them. When done, "
            "produce Section 1 (fenced csv block) and Section 2 (## Decision "
            "log) exactly per the output format."
        )})
    else:
        parts.append({"type": "text", "text":
                      "Now produce Section 1 (fenced csv block) and Section 2 "
                      "(## Decision log) exactly per the output format."})
    return parts


# ---------------------------------------------------------------------------
# Agentic tool execution
# ---------------------------------------------------------------------------

AGENTIC_TOOLS = [
    {
        "name": "get_page",
        "description": (
            "Render one PDF page at high resolution and return it as an "
            "image. Use this to read any page whose thumbnail is too small."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "page": {"type": "integer", "description": "1-based page number"},
                "dpi": {"type": "integer",
                        "description": "render DPI, 72-300 (default 300)"},
            },
            "required": ["page"],
        },
    },
    {
        "name": "zoom",
        "description": (
            "Crop a region of a PDF page and return it rendered at 300 dpi. "
            "Coordinates are fractions of page width/height: x0,y0 = top-left, "
            "x1,y1 = bottom-right (0.0-1.0). Use for dense table cells or "
            "small print you cannot read confidently from the full page."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "page": {"type": "integer", "description": "1-based page number"},
                "x0": {"type": "number"}, "y0": {"type": "number"},
                "x1": {"type": "number"}, "y1": {"type": "number"},
            },
            "required": ["page", "x0", "y0", "x1", "y1"],
        },
    },
    {
        "name": "check_prior",
        "description": (
            "Look up the prior-state rows (already-digitised values from "
            "earlier sitreps) for a health zone, optionally filtered to one "
            "metric. Returns the most recent value per metric. Use this to "
            "verify carry-forward values for cumulative metrics."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "nom": {"type": "string",
                        "description": "zone name (any spelling) or DRC"},
                "metric": {"type": "string",
                           "description": "optional metric token filter"},
            },
            "required": ["nom"],
        },
    },
]


class SitrepContext:
    """Per-sitrep state backing the agentic tools."""

    def __init__(self, n: int, info: dict):
        self.pdf = C.pdf_path(n)
        self.pages = int(info["pages"])
        report_date = dt.date.fromisoformat(info["report_date"])
        self.prior = prior_state_rows(report_date)
        self._norm_cache: dict[str, str] = {}

    @staticmethod
    def _norm(s: str) -> str:
        import unicodedata
        s = unicodedata.normalize("NFKD", s)
        s = "".join(c for c in s if not unicodedata.combining(c))
        return re.sub(r"[\s\-_']+", "", s).lower()

    def tool_get_page(self, page: int, dpi: int = C.AGENTIC_ZOOM_DPI) -> list[dict]:
        if not 1 <= page <= self.pages:
            return [{"type": "text", "text":
                     f"error: page {page} out of range (1-{self.pages})"}]
        dpi = max(72, min(int(dpi or C.AGENTIC_ZOOM_DPI), C.AGENTIC_ZOOM_DPI))
        return [img_block(render_page(self.pdf, page, dpi))]

    def tool_zoom(self, page: int, x0: float, y0: float,
                  x1: float, y1: float) -> list[dict]:
        if not 1 <= page <= self.pages:
            return [{"type": "text", "text":
                     f"error: page {page} out of range (1-{self.pages})"}]
        from PIL import Image
        x0, x1 = sorted((max(0.0, min(1.0, x0)), max(0.0, min(1.0, x1))))
        y0, y1 = sorted((max(0.0, min(1.0, y0)), max(0.0, min(1.0, y1))))
        if x1 - x0 < 0.02 or y1 - y0 < 0.02:
            return [{"type": "text", "text":
                     "error: region too small; use fractions of the page "
                     "(e.g. x0=0.1,y0=0.3,x1=0.9,y1=0.6)"}]
        full = Image.open(io.BytesIO(render_page(self.pdf, page, C.AGENTIC_ZOOM_DPI)))
        w, h = full.size
        crop = full.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
        buf = io.BytesIO()
        crop.save(buf, format="PNG")
        return [img_block(buf.getvalue())]

    def tool_check_prior(self, nom: str, metric: str | None = None) -> list[dict]:
        target = self._norm(nom)
        latest: dict[str, tuple[str, str, str]] = {}  # metric -> (date, nom, value)
        for m, zn, d, v in self.prior:
            if self._norm(zn) != target:
                continue
            if metric and m != metric.strip():
                continue
            if m not in latest or d > latest[m][0]:
                latest[m] = (d, zn, v)
        if not latest:
            return [{"type": "text", "text":
                     f"no prior rows found for nom={nom!r}"
                     + (f" metric={metric!r}" if metric else "")}]
        out = [{"metric": m, "nom": t[1], "latest_date": t[0], "value": t[2]}
               for m, t in sorted(latest.items())]
        return [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]

    def execute(self, name: str, args: dict) -> list[dict]:
        try:
            if name == "get_page":
                return self.tool_get_page(int(args["page"]),
                                          int(args.get("dpi") or C.AGENTIC_ZOOM_DPI))
            if name == "zoom":
                return self.tool_zoom(int(args["page"]), float(args["x0"]),
                                      float(args["y0"]), float(args["x1"]),
                                      float(args["y1"]))
            if name == "check_prior":
                return self.tool_check_prior(str(args["nom"]),
                                             args.get("metric"))
            return [{"type": "text", "text": f"error: unknown tool {name}"}]
        except Exception as e:  # tool errors go back to the model, not up
            return [{"type": "text", "text": f"error: {e}"}]


# ---------------------------------------------------------------------------
# Provider adapters
# ---------------------------------------------------------------------------

def usage_dict(model: str | None, in_tok: int, out_tok: int) -> dict:
    u = {"input_tokens": int(in_tok), "output_tokens": int(out_tok)}
    price = C.PRICES_PER_MTOK.get(model or "")
    if price:
        u["cost_usd"] = round(in_tok / 1e6 * price[0] + out_tok / 1e6 * price[1], 4)
    return u


def add_usage(a: dict, b: dict) -> dict:
    out = {k: a.get(k, 0) + b.get(k, 0) for k in ("input_tokens", "output_tokens")}
    if "cost_usd" in a or "cost_usd" in b:
        out["cost_usd"] = round(a.get("cost_usd", 0) + b.get("cost_usd", 0), 4)
    return out


class AnthropicAdapter:
    supports_agentic = True

    def __init__(self, model: str, thinking: bool = False):
        # Internal API keys are disabled org-wide; the SDK must fall through
        # to ambient OAuth/WIF credentials. A stale ANTHROPIC_API_KEY in the
        # environment would shadow that, so drop it in-process.
        os.environ.pop("ANTHROPIC_API_KEY", None)
        import anthropic  # deferred so other adapters work without the SDK
        self.client = anthropic.Anthropic()
        self.model = model
        # Adaptive thinking shares the max_tokens budget; on dense 12-page
        # scans it can consume the entire budget before any visible output
        # (observed on sitrep 008). Default off for this transcription task.
        self.thinking = thinking

    def _stream(self, messages: list, system: str, tools=None, tool_choice=None):
        kwargs = {}
        if self.thinking:
            kwargs["thinking"] = {"type": "adaptive"}
        if tools is not None:
            kwargs["tools"] = tools
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
        with self.client.messages.stream(
            model=self.model,
            max_tokens=C.MAX_OUTPUT_TOKENS,
            system=system,
            messages=messages,
            **kwargs,
        ) as stream:
            return stream.get_final_message()

    @staticmethod
    def _refusal_info(msg) -> dict | None:
        """Capture safety-classifier refusals verbatim (never worked around)."""
        if msg.stop_reason != "refusal":
            return None
        sd = getattr(msg, "stop_details", None)
        return {
            "stop_reason": "refusal",
            "category": getattr(sd, "category", None),
            "explanation": getattr(sd, "explanation", None),
        }

    def generate(self, system: str, user_content: list[dict], sitrep: int,
                 ctx: SitrepContext | None = None) -> tuple[str, dict]:
        msg = self._stream([{"role": "user", "content": user_content}], system)
        if msg.stop_reason == "max_tokens":
            print(f"  WARNING: sitrep {sitrep:03d} hit max_tokens; output truncated",
                  file=sys.stderr)
        usage = usage_dict(self.model, msg.usage.input_tokens,
                           msg.usage.output_tokens)
        refusal = self._refusal_info(msg)
        if refusal:
            usage["refusal"] = refusal
            print(f"  REFUSAL on sitrep {sitrep:03d}: {refusal}", file=sys.stderr)
        text = "".join(b.text for b in msg.content if b.type == "text")
        return text, usage

    def generate_agentic(self, system: str, user_content: list[dict],
                         sitrep: int, ctx: SitrepContext) -> tuple[str, dict]:
        messages = [{"role": "user", "content": user_content}]
        usage = usage_dict(self.model, 0, 0)
        tool_calls = 0
        for turn in range(C.AGENTIC_MAX_TURNS + 1):
            force_final = turn == C.AGENTIC_MAX_TURNS
            msg = self._stream(
                messages, system, tools=AGENTIC_TOOLS,
                tool_choice={"type": "none"} if force_final else None,
            )
            usage = add_usage(usage, usage_dict(
                self.model, msg.usage.input_tokens, msg.usage.output_tokens))
            refusal = self._refusal_info(msg)
            if refusal:
                usage["refusal"] = refusal
                usage["tool_calls"] = tool_calls
                print(f"  REFUSAL on sitrep {sitrep:03d}: {refusal}",
                      file=sys.stderr)
                text = "".join(b.text for b in msg.content if b.type == "text")
                return text, usage
            messages.append({"role": "assistant", "content": msg.content})
            if msg.stop_reason != "tool_use":
                text = "".join(b.text for b in msg.content if b.type == "text")
                usage["tool_calls"] = tool_calls
                return text, usage
            results = []
            for block in msg.content:
                if block.type == "tool_use":
                    tool_calls += 1
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": ctx.execute(block.name, dict(block.input)),
                    })
            if turn == C.AGENTIC_MAX_TURNS - 1:
                results.append({"type": "text", "text": (
                    "Tool budget exhausted. Produce the final answer "
                    "(Section 1 + Section 2) now."
                )})
            messages.append({"role": "user", "content": results})
        raise RuntimeError("agentic loop did not terminate")  # unreachable


class GeminiAdapter:
    """Google Gemini via the google-genai SDK (single-shot only).

    Credential resolution, in order:
      1. GEMINI_API_KEY / GOOGLE_API_KEY env var (Gemini Developer API)
      2. Vertex AI: GOOGLE_CLOUD_PROJECT (or GOOGLE_GENAI_PROJECT) + ambient
         ADC / `gcloud auth` credentials.
    Raises SystemExit with the exact missing credential otherwise.
    """

    supports_agentic = False

    def __init__(self, model: str, thinking: bool = False):
        try:
            from google import genai
        except ImportError:
            raise SystemExit(
                "google-genai SDK not installed: pip install google-genai")
        self.genai = genai
        self.model = model
        if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            self.client = genai.Client()
            return
        project = (os.environ.get("GOOGLE_GENAI_PROJECT")
                   or os.environ.get("GOOGLE_CLOUD_PROJECT")
                   or os.environ.get("CLOUDSDK_CORE_PROJECT"))
        if project:
            try:
                # genai.Client is lazy about credentials; validate ADC now so
                # a dead token fails here with a clear message, not mid-run.
                import google.auth
                import google.auth.transport.requests
                creds, _ = google.auth.default()
                creds.refresh(google.auth.transport.requests.Request())
                self.client = genai.Client(
                    vertexai=True, project=project,
                    location=os.environ.get("GOOGLE_CLOUD_LOCATION", "global"))
                return
            except Exception as e:
                raise SystemExit(
                    f"Vertex AI auth failed for project {project!r}: {e}\n"
                    "Fix: run `gcloud auth application-default login`, or "
                    "export GEMINI_API_KEY (https://aistudio.google.com/apikey).")
        raise SystemExit(
            "No Google credentials found. Export GEMINI_API_KEY (or "
            "GOOGLE_API_KEY), or set GOOGLE_CLOUD_PROJECT with valid ADC "
            "(`gcloud auth application-default login`) for Vertex AI.")

    def generate(self, system: str, user_content: list[dict], sitrep: int,
                 ctx=None) -> tuple[str, dict]:
        from google.genai import types
        parts = []
        for p in user_content:
            if p["type"] == "text":
                parts.append(types.Part.from_text(text=p["text"]))
            elif p["type"] in ("image", "document"):  # document = native PDF
                parts.append(types.Part.from_bytes(
                    data=base64.standard_b64decode(p["source"]["data"]),
                    mime_type=p["source"]["media_type"]))
        resp = self.client.models.generate_content(
            model=self.model,
            contents=[types.Content(role="user", parts=parts)],
            config=types.GenerateContentConfig(
                system_instruction=system,
                max_output_tokens=C.MAX_OUTPUT_TOKENS,
            ),
        )
        text = resp.text or ""
        um = resp.usage_metadata
        return text, usage_dict(self.model,
                                um.prompt_token_count or 0,
                                (um.candidates_token_count or 0)
                                + (um.thoughts_token_count or 0))


class MockAdapter:
    """Replays canned outputs from eval/mock/sitrep_NNN.md (scorer smoke test)."""

    supports_agentic = False

    def __init__(self, model: str, thinking: bool = False):
        self.model = f"mock({model})"

    def generate(self, system: str, user_content: list[dict], sitrep: int,
                 ctx=None) -> tuple[str, dict]:
        p = C.MOCK_DIR / f"sitrep_{sitrep:03d}.md"
        if not p.exists():
            raise SystemExit(f"No mock output at {p}")
        return p.read_text(encoding="utf-8"), usage_dict(None, 0, 0)


ADAPTERS = {"anthropic": AnthropicAdapter, "gemini": GeminiAdapter,
            "mock": MockAdapter}


# ---------------------------------------------------------------------------
# Output parsing & self-consistency voting
# ---------------------------------------------------------------------------

HEADER_RE = r"metric,nom,date,value(?:,evidence)?"
CSV_BLOCK_RE = re.compile(rf"```(?:csv)?\s*\n({HEADER_RE}\n.*?)```", re.S)
# Fallback for truncated output (max_tokens hit before the closing fence):
CSV_OPEN_RE = re.compile(rf"```(?:csv)?\s*\n({HEADER_RE}\n.*)\Z", re.S)


def parse_output(raw: str) -> tuple[str, str]:
    """Return (pred_csv, decision_log).

    Models sometimes split Section 1 across several fenced csv blocks
    (observed in agentic mode); all blocks are concatenated, keeping a single
    header row. The 4-column (no evidence) and 5-column headers are both
    accepted; the header of the first block wins.
    """
    blocks = CSV_BLOCK_RE.findall(raw)
    if not blocks:
        m = CSV_OPEN_RE.search(raw)
        blocks = [m.group(1)] if m else []
    rows: list[str] = []
    header = None
    for b in blocks:
        for line in b.strip().splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if re.fullmatch(HEADER_RE, stripped):
                header = header or stripped
                continue
            rows.append(line.rstrip())
    pred_csv = (header or "metric,nom,date,value") + "\n" + "\n".join(rows) + "\n" \
        if rows else ""
    log_idx = raw.find("## Decision log")
    decision_log = raw[log_idx:].strip() if log_idx >= 0 else ""
    return pred_csv, decision_log


def majority_vote(pred_csvs: list[str]) -> tuple[str, str]:
    """Cell-wise majority vote across N runs.

    Keys are (metric, canonical nom, date). A key is kept if present in more
    than half of the runs; its value is the modal normalized value (ties ->
    the value from the earliest run). Returns (merged_csv, disagreements_csv).
    """
    from tools.extraction_eval.score import Canonicalizer, norm_value
    canon = Canonicalizer()
    n_runs = len(pred_csvs)
    per_run: list[dict[tuple, tuple[str, str]]] = []  # key -> (value, evidence)
    for text in pred_csvs:
        cells: dict[tuple, tuple[str, str]] = {}
        for r in csv.DictReader(io.StringIO(text)):
            if not (r.get("metric") and r.get("nom") and r.get("date")):
                continue
            key = (r["metric"].strip(), canon.resolve(r["nom"]), r["date"].strip())
            if key not in cells:  # first occurrence wins within a run
                cells[key] = (norm_value(r.get("value", "")),
                              (r.get("evidence") or "").strip())
        per_run.append(cells)

    all_keys = sorted(set().union(*per_run)) if per_run else []
    merged_buf = io.StringIO()
    mw = csv.writer(merged_buf)
    mw.writerow(["metric", "nom", "date", "value", "evidence"])
    dis_buf = io.StringIO()
    dw = csv.writer(dis_buf)
    dw.writerow(["metric", "nom", "date", "votes", "chosen"])
    for key in all_keys:
        votes = [run.get(key) for run in per_run]
        present = [v[0] for v in votes if v is not None]
        counts = Counter(present)
        # earliest-run tiebreak: Counter.most_common is insertion-ordered for ties
        chosen_value, _ = counts.most_common(1)[0]
        evidence = next((v[1] for v in votes
                         if v is not None and v[0] == chosen_value and v[1]), "")
        keep = len(present) > n_runs / 2
        unanimous = len(present) == n_runs and len(counts) == 1
        if not unanimous:
            vote_str = "; ".join(f"{v}:{c}" for v, c in counts.most_common())
            if len(present) < n_runs:
                vote_str += f"; <absent>:{n_runs - len(present)}"
            dw.writerow([key[0], key[1], key[2], vote_str,
                         chosen_value if keep else "<dropped>"])
        if keep:
            mw.writerow([key[0], key[1], key[2], chosen_value, evidence])
    return merged_buf.getvalue(), dis_buf.getvalue()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sitreps", required=True,
                    help="comma-separated sitrep numbers, e.g. 1,2,4")
    ap.add_argument("--model", default=None,
                    help=f"default: {C.DEFAULT_MODEL} (anthropic) / "
                         f"{C.DEFAULT_GEMINI_MODEL} (gemini)")
    ap.add_argument("--adapter", default="anthropic", choices=sorted(ADAPTERS))
    ap.add_argument("--mode", default="single", choices=["single", "agentic"])
    ap.add_argument("--input-mode", default="hybrid",
                    choices=["text", "pixels", "hybrid", "native", "code"],
                    help="single-shot input assembly (agentic ignores this); "
                         "'code' = pdfplumber tables + text layer, "
                         "born-digital PDFs only")
    ap.add_argument("--self-consistency", type=int, default=1, metavar="N",
                    help="N independent runs + cell-wise majority vote")
    ap.add_argument("--out", required=True, help="output dir, e.g. results/run1")
    ap.add_argument("--dpi", type=int, default=C.RASTER_DPI)
    ap.add_argument("--thinking", action="store_true",
                    help="enable adaptive thinking (shares the max_tokens budget)")
    ap.add_argument("--workers", type=int, default=1, metavar="W",
                    help="run up to W sitreps concurrently (independent API "
                         "calls; outputs are per-sitrep files, so safe)")
    args = ap.parse_args()

    sitreps = [int(s) for s in args.sitreps.split(",")]
    for n in sitreps:
        C.assert_dev_sitrep(n)  # holdout gate

    model = args.model or (C.DEFAULT_GEMINI_MODEL if args.adapter == "gemini"
                           else C.DEFAULT_MODEL)
    manifest = load_manifest()
    outdir = (C.HARNESS_ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    adapter = ADAPTERS[args.adapter](model, thinking=args.thinking)
    if args.mode == "agentic" and not adapter.supports_agentic:
        raise SystemExit(f"--mode agentic is not supported by the "
                         f"{args.adapter} adapter")
    system = C.SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")

    meta = {"model": adapter.model, "adapter": args.adapter, "mode": args.mode,
            "input_mode": args.input_mode,
            "self_consistency": args.self_consistency, "dpi": args.dpi,
            "workers": args.workers, "sitreps": {}}

    def process(n: int) -> tuple[int, dict, str]:
        """One sitrep end-to-end. Touches only sitrep_NNN_* files."""
        info = manifest[n]
        t0 = time.time()
        usage = usage_dict(None, 0, 0)
        raws, csvs, logs = [], [], []
        for k in range(args.self_consistency):
            ctx = SitrepContext(n, info) if args.mode == "agentic" else None
            user_content = build_user_content(n, info, args.dpi,
                                              input_mode=args.input_mode,
                                              agentic=args.mode == "agentic")
            if args.mode == "agentic":
                raw, u = adapter.generate_agentic(system, user_content, n, ctx)
            else:
                raw, u = adapter.generate(system, user_content, n)
            usage = add_usage(usage, u)
            if "tool_calls" in u:
                usage["tool_calls"] = usage.get("tool_calls", 0) + u["tool_calls"]
            if "refusal" in u:
                usage["refusal"] = u["refusal"]  # recorded verbatim, never retried
            pred_csv, decision_log = parse_output(raw)
            raws.append(raw); csvs.append(pred_csv); logs.append(decision_log)
            if args.self_consistency > 1:
                (outdir / f"sitrep_{n:03d}_run{k + 1}_raw.md").write_text(
                    raw, encoding="utf-8")

        if args.self_consistency > 1:
            pred_csv, disagreements = majority_vote(csvs)
            (outdir / f"sitrep_{n:03d}_disagreements.csv").write_text(
                disagreements, encoding="utf-8")
            n_disagree = max(0, disagreements.count("\n") - 1)
        else:
            pred_csv = csvs[0]
            n_disagree = None
        elapsed = round(time.time() - t0, 1)

        (outdir / f"sitrep_{n:03d}_raw.md").write_text(raws[0], encoding="utf-8")
        (outdir / f"sitrep_{n:03d}_pred.csv").write_text(pred_csv, encoding="utf-8")
        (outdir / f"sitrep_{n:03d}_decision_log.md").write_text(
            logs[0], encoding="utf-8")
        n_rows = max(0, pred_csv.count("\n") - 1)
        line = (f"sitrep {n:03d} ({info['report_date']}, "
                f"{'text+vision' if info['text_extractable'] else 'vision-only'}, "
                f"{args.mode}): {n_rows} predicted rows, {elapsed}s, "
                f"${usage.get('cost_usd', '?')}")
        if n_disagree is not None:
            line += f", {n_disagree} vote splits"
        if "tool_calls" in usage:
            line += f", {usage['tool_calls']} tool calls"
        entry = {
            "pred_rows": n_rows, "seconds": elapsed,
            "parsed_csv": bool(pred_csv), "usage": usage,
            **({"vote_splits": n_disagree} if n_disagree is not None else {}),
        }
        return n, entry, line

    if args.workers > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            results = list(pool.map(process, sitreps))
    else:
        results = [process(n) for n in sitreps]
    for n, entry, line in results:
        print(line, flush=True)
        meta["sitreps"][f"{n:03d}"] = entry

    (outdir / "run_meta.json").write_text(json.dumps(meta, indent=2) + "\n",
                                          encoding="utf-8")
    print(f"Wrote {outdir}/run_meta.json — next: python -m tools.extraction_eval.score --run {outdir}")


if __name__ == "__main__":
    main()
