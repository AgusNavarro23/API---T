import sys
import fitz  # PyMuPDF


def analyze_layout(pdf_path: str):
    doc = fitz.open(pdf_path)
    print(f"Archivo: {pdf_path}")
    print(f"Paginas: {len(doc)}")
    print()

    for page_num, page in enumerate(doc):
        print(f"{'='*80}")
        print(f"PAGINA {page_num + 1} (tamano: {page.rect.width:.0f} x {page.rect.height:.0f})")
        print(f"{'='*80}")

        blocks = page.get_text("dict")["blocks"]
        items = []

        for b in blocks:
            if b["type"] != 0:  # saltar imagenes
                continue
            for line in b["lines"]:
                x0, y0, x1, y1 = line["bbox"]
                text = "".join(span["text"] for span in line["spans"]).strip()
                if text:
                    items.append((y0, x0, text, x0, y0, x1, y1))

        items.sort(key=lambda t: (t[0], t[1]))

        print(f"{'Linea':<6} {'Y0':<8} {'X0':<8} {'Texto':<50} {'BBox (x0,y0,x1,y1)'}")
        print("-" * 100)
        for i, (y0, x0, text, bx0, by0, bx1, by1) in enumerate(items, 1):
            truncated = text[:60] + "..." if len(text) > 60 else text
            bbox_str = f"({bx0:.0f},{by0:.0f},{bx1:.0f},{by1:.0f})"
            print(f"{i:<6} {y0:<8.0f} {x0:<8.0f} {truncated:<50} {bbox_str}")

    doc.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso: python analyze_layout.py <ruta_al_pdf>")
        sys.exit(1)
    analyze_layout(sys.argv[1])
