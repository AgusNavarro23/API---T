#!/usr/bin/env python
"""Batch test spatial vs regex extraction on all sample PDFs."""
import sys, os, json, glob

sys.path.insert(0, os.path.dirname(__file__))
from extractor import extraer_espacial, extraer_con_regex, extraer_texto_pdf_legacy

PDF_DIR = os.path.join(os.path.dirname(__file__), "..", "web", "public", "uploads", "pdfs")
PDF_DIR = os.path.normpath(PDF_DIR)

pdfs = sorted(glob.glob(os.path.join(PDF_DIR, "*.pdf")))
print(f"Found {len(pdfs)} PDFs\n")

fields = ["nro_registro", "cuit_escribano", "nro_escritura", "codigo_dj",
          "fecha_acto", "fecha_vto", "arancel_tip", "rubro_a", "rubro_b",
          "rubro_c", "rubro_d", "total_general"]

results = []
errors = []

for p in pdfs:
    name = os.path.basename(p)
    try:
        esp = extraer_espacial(p, name) or {}
        texto = extraer_texto_pdf_legacy(p)
        reg = extraer_con_regex(texto, name) or {}
    except Exception as e:
        errors.append((name, str(e)))
        continue

    row = {"archivo": name}
    ok = 0
    for f in fields:
        ev = esp.get(f)
        rv = reg.get(f)
        match = str(ev) == str(rv)
        row[f] = {"espacial": ev, "regex": rv, "ok": match}
        if match:
            ok += 1
    row["coinciden"] = ok
    row["total_campos"] = len(fields)
    results.append(row)

# Summary
total = len(results)
total_ok = sum(1 for r in results if r["coinciden"] == r["total_campos"])
field_ok = {f: 0 for f in fields}
for r in results:
    for f in fields:
        if r[f]["ok"]:
            field_ok[f] += 1

print(f"=== RESULTADOS: {total} PDFs procesados, {total_ok} con 100% coincidencia ===")
if errors:
    print(f"\nErrores ({len(errors)}):")
    for name, err in errors:
        print(f"  {name}: {err}")

print(f"\nCoincidencia por campo ({total} PDFs):")
for f in fields:
    pct = field_ok[f] / total * 100 if total else 0
    print(f"  {f:20s} {field_ok[f]:3d}/{total} ({pct:5.1f}%)")

worst = sorted(results, key=lambda r: r["coinciden"])[:5]
print(f"\nPeores 5:")
for r in worst:
    print(f"  {r['archivo']}: {r['coinciden']}/{r['total_campos']} campos coinciden")
    for f in fields:
        if not r[f]["ok"]:
            print(f"    {f}: espacial={r[f]['espacial']!r}  regex={r[f]['regex']!r}")

# Save full results
out_path = os.path.join(os.path.dirname(__file__), "..", "batch_results.json")
with open(out_path, "w", encoding="utf-8") as f:
    json.dump({"total": total, "coincidencia_total": total_ok, "por_campo": field_ok, "resultados": results}, f, indent=2, default=str)
print(f"\nResultados guardados en {out_path}")
