import fitz  
import os  
  
pdf_dir = '../web/public/uploads/pdfs'  
for fname in sorted(os.listdir(pdf_dir))[:10]:  
    if not fname.endswith('.pdf'): continue  
    doc = fitz.open(os.path.join(pdf_dir, fname))  
    blocks = doc[0].get_text('dict')['blocks']  
    for b in blocks:  
        if b['type'] != 0: continue  
        for line in b['lines']:  
            text = ''.join([s['text'] for s in line['spans']])  
            if 'Observaciones' in text:  
                print(f'{fname}: Found Observaciones')  
    doc.close()  
