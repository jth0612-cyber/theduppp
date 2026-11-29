import pypdfium2 as pdfium, glob, os, sys
src = "C:/Users/jsmd9/OneDrive/Desktop/TH/management/아이콘 및 교재"
for i, f in enumerate(sorted(glob.glob(src + "/*.pdf"))):
    pdf = pdfium.PdfDocument(f); n = len(pdf); w, h = pdf[0].get_size()
    print(i, os.path.basename(f), n, "pages", round(w / 72 * 25.4), "x", round(h / 72 * 25.4), "mm")
    for p in range(min(n, 2)):
        pw, ph = pdf[p].get_size()
        img = pdf[p].render(scale=2200 / max(pw, ph)).to_pil().convert("RGB")
        img.save("c%d_p%d.png" % (i, p + 1)); print("  page", p + 1, img.size)
