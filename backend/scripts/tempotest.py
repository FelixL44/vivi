"""Tempotest: Wie schnell ist Vivi auf diesem Rechner?

Misst mit zwei kleinen Beispieldateien das Einlesen (Text-PDF und Scan), die Embeddings und die Antwortzeit
der Chat-Modelle mit einem echten Chat-Prompt (5 Quellen + Frage). Ollama muss laufen.

Aufruf (aus backend/):  uv run python scripts/tempotest.py [--modelle qwen2.5:7b,qwen2.5:3b]
Für Entwickler: --nur-cpu und --threads N simulieren grob einen langsameren Rechner.
"""

import argparse
import os
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path

import httpx

from studirag.chat import FAST_SOURCES, SOURCES, build_messages, label
from studirag.settings import DEFAULTS, RECOMMENDED_CHAT_MODEL

FILES = Path(__file__).parent / "tempotest_files"
OLLAMA = DEFAULTS["ollama_url"]
SOURCE_TEXT = (  # ~500 Tokens je Quelle, wie ein echter Chunk
    "Piaget beschreibt die kognitive Entwicklung in vier Stufen. In der sensumotorischen Stufe erschließt sich der "
    "Säugling die Welt über Wahrnehmung und Bewegung; Objektpermanenz entsteht ab etwa acht Monaten. Im "
    "präoperationalen Denken zentrieren Kinder auf ein Merkmal und lösen Erhaltungsaufgaben noch nicht. "
) * 6


def sysctl(key: str) -> str:
    return subprocess.run(["sysctl", "-n", key], capture_output=True, text=True).stdout.strip()


def system_info() -> dict:
    return {
        "cpu": sysctl("machdep.cpu.brand_string") or platform.processor(),
        "kerne": int(sysctl("hw.physicalcpu") or os.cpu_count() or 1),
        "ram_gb": round(int(sysctl("hw.memsize") or 0) / 2**30, 1),
        "macos": platform.mac_ver()[0],
        "arch": platform.machine(),
    }


def bench_docling(threads: int, cpu_only: bool) -> dict:
    from docling.datamodel.accelerator_options import AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import OcrMacOptions, PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    from studirag.indexing import models_dir

    ocr = OcrMacOptions(lang=["de-DE", "en-US"]) if sys.platform == "darwin" else RapidOcrOptions()
    options = PdfPipelineOptions(
        artifacts_path=models_dir(),
        ocr_options=ocr,
        accelerator_options=AcceleratorOptions(num_threads=threads, device="cpu" if cpu_only else "auto"),
    )
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    text_pdf, scan_pdf = FILES / "Skript_Piaget.pdf", FILES / "VL05_Varianzanalyse_Scan.pdf"
    t = time.perf_counter()
    converter.convert(text_pdf)  # erster Lauf lädt die Modelle
    first = time.perf_counter() - t
    t = time.perf_counter()
    converter.convert(text_pdf)
    text_page = (time.perf_counter() - t) / 4
    t = time.perf_counter()
    converter.convert(scan_pdf)
    scan_page = (time.perf_counter() - t) / 2
    return {
        "laden_s": first - 4 * text_page,
        "text_s_pro_seite": text_page,
        "scan_s_pro_seite": scan_page,
        "speicher_gb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**30,  # macOS: Bytes
    }


def ollama_options(cpu_only: bool, threads: int | None) -> dict:
    options = {"num_gpu": 0} if cpu_only else {}
    if threads:
        options["num_thread"] = threads
    return options


def loaded_size_gb(model: str) -> float:
    for m in httpx.get(f"{OLLAMA}/api/ps", timeout=10).json().get("models", []):
        if m["name"].removesuffix(":latest") == model.removesuffix(":latest"):
            return m["size"] / 2**30
    return 0.0


def bench_embed(options: dict) -> dict:
    model = DEFAULTS["embed_model"]
    httpx.post(f"{OLLAMA}/api/embed", json={"model": model, "input": ["Aufwärmen"], "options": options}, timeout=600)
    t = time.perf_counter()
    httpx.post(f"{OLLAMA}/api/embed", json={"model": model, "input": [SOURCE_TEXT] * 16, "options": options}, timeout=1800)
    return {"s_pro_chunk": (time.perf_counter() - t) / 16, "speicher_gb": loaded_size_gb(model)}


def bench_chat(model: str, options: dict, fast: bool) -> dict:
    def ask(variant: int) -> dict:
        # jede Runde andere Quellen: sonst rechnet Ollama den gleichen Prompt nicht neu (Cache) und wirkt zu schnell
        sources = [
            {"n": n, "label": label(f"Skript_{variant}_{n}.pdf", n, ""), "text": f"Abschnitt {variant}.{n}: {SOURCE_TEXT}"}
            for n in range(1, (FAST_SOURCES if fast else SOURCES) + 1)
        ]
        messages = build_messages(f"Ab wann entsteht Objektpermanenz? (Runde {variant})", sources, [], short_answer=fast)
        body = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": False,
            "keep_alive": "5m",
            "options": {"temperature": 0.2, "num_ctx": 8192, "num_predict": 80 if fast else 150, **options},
        }
        r = httpx.post(f"{OLLAMA}/api/chat", json=body, timeout=3600)
        r.raise_for_status()
        return r.json()

    cold, warm = ask(1), ask(2)
    ns = 1e9
    return {
        "laden_s": cold.get("load_duration", 0) / ns,
        "prompt_tokens": warm["prompt_eval_count"],
        "bis_erstes_wort_s": warm["prompt_eval_duration"] / ns,
        "tokens_pro_s": warm["eval_count"] / (warm["eval_duration"] / ns),
        "speicher_gb": loaded_size_gb(model),
    }


def unload(model: str) -> None:
    httpx.post(f"{OLLAMA}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--modelle", default=RECOMMENDED_CHAT_MODEL, help="Komma-getrennt, z. B. qwen2.5:7b,qwen2.5:3b")
    parser.add_argument("--nur-cpu", action="store_true", help="ohne Grafikchip rechnen (simuliert Intel-Macs)")
    parser.add_argument("--threads", type=int, help="Rechenkerne begrenzen (Simulation)")
    parser.add_argument("--ohne-docling", action="store_true")
    parser.add_argument("--schnell", action="store_true", help="Schnellmodus messen: 3 Quellen, knappe Antworten")
    args = parser.parse_args()

    info = system_info()
    threads = args.threads or info["kerne"]
    print(f"Rechner: {info['cpu']}, {info['kerne']} Kerne, {info['ram_gb']} GB RAM, macOS {info['macos']} ({info['arch']})")
    if args.nur_cpu or args.threads:
        print(f"Simulation: {'nur CPU, ' if args.nur_cpu else ''}{threads} Threads")
    try:
        httpx.get(f"{OLLAMA}/api/tags", timeout=5)
    except httpx.HTTPError:
        raise SystemExit("Ollama läuft nicht. Bitte die Ollama-App starten und den Test wiederholen.") from None
    options = ollama_options(args.nur_cpu, args.threads)

    lines = []
    if not args.ohne_docling:
        print("\nTeste das Einlesen von Dateien …", flush=True)
        d = bench_docling(threads, args.nur_cpu)
        print(f"  Lesemodelle laden: {d['laden_s']:.0f} s (einmal pro Start)")
        print(f"  Text-PDF: {d['text_s_pro_seite']:.1f} s pro Seite, Scan: {d['scan_s_pro_seite']:.1f} s pro Seite")
        print(f"  Arbeitsspeicher beim Einlesen: {d['speicher_gb']:.1f} GB")
        lines.append(f"docling={d['text_s_pro_seite']:.2f}/{d['scan_s_pro_seite']:.2f}s/S,{d['speicher_gb']:.1f}GB")

    print("\nTeste die Embeddings (bge-m3) …", flush=True)
    e = bench_embed(options)
    print(f"  {e['s_pro_chunk']:.2f} s pro Abschnitt, {e['speicher_gb']:.1f} GB im Arbeitsspeicher")
    lines.append(f"embed={e['s_pro_chunk']:.2f}s,{e['speicher_gb']:.1f}GB")
    if not args.ohne_docling:
        # ~1,2 Abschnitte pro Seite (gemessen an den Testdaten)
        for pages in (30, 300):
            text_min = pages * (d["text_s_pro_seite"] + 1.2 * e["s_pro_chunk"]) / 60
            scan_min = pages * (d["scan_s_pro_seite"] + 1.2 * e["s_pro_chunk"]) / 60
            print(f"  → {pages} Seiten einlesen: ca. {text_min:.0f} min (Text-PDF), {scan_min:.0f} min (Scan)")

    for model in args.modelle.split(","):
        print(f"\nTeste Chat-Modell {model} …", flush=True)
        try:
            c = bench_chat(model, options, args.schnell)
        except httpx.HTTPStatusError as err:
            print(f"  übersprungen: {err.response.text[:120]} (installieren mit: ollama pull {model})")
            continue
        answer_tokens = 80 if args.schnell else 200  # ~3 Sätze im Schnellmodus, sonst ~150 Wörter
        answer_s = c["bis_erstes_wort_s"] + answer_tokens / c["tokens_pro_s"]
        print(f"  Modell laden: {c['laden_s']:.0f} s (nur bei der ersten Frage)")
        print(f"  Erstes Wort nach {c['bis_erstes_wort_s']:.0f} s ({c['prompt_tokens']} Tokens Quellen gelesen)")
        length = "kurze Antwort (~3 Sätze)" if args.schnell else "Antwort mit ~150 Wörtern"
        print(f"  Danach {c['tokens_pro_s']:.1f} Tokens/s → {length} ist nach ca. {answer_s:.0f} s fertig")
        print(f"  Arbeitsspeicher: {c['speicher_gb']:.1f} GB")
        lines.append(f"{model}=ttft{c['bis_erstes_wort_s']:.1f}s,{c['tokens_pro_s']:.1f}tok/s,{c['speicher_gb']:.1f}GB")
        unload(model)

    print("\nZum Weitergeben (enthält keine Inhalte):")
    mode = " | schnell" if args.schnell else ""
    print(f"TEMPOTEST {info['cpu']} | {info['kerne']}K {info['ram_gb']}GB macOS {info['macos']}{mode} | " + " | ".join(lines))


if __name__ == "__main__":
    main()
