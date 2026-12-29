#!/usr/bin/env python3
"""Render a job card PNG from the brand template.

    python3 brand/make_card.py --role "Executive Sales" --hotel "Marriott Mena House Cairo" \
        --city Cairo --posted "28 Dec 2026" --out /tmp/card.png

Needs Google Chrome (headless) for rendering. The template, fonts, logo and
icons live in this folder, so it works from any checkout.
"""
import argparse, json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

def build(args):
    html = open(os.path.join(HERE, "card-template.html"), encoding="utf-8").read()
    # The HTML is rendered from a temp file, so every asset needs an absolute
    # file:// URL or the browser falls back to system fonts.
    for name in sorted(os.listdir(HERE)):
        if name.endswith(".ttf"):
            html = html.replace('url("%s")' % name, 'url("file://%s/%s")' % (HERE, name))
    html = html.replace('src="logo-base.png"', 'src="file://%s/logo-base.png"' % HERE)
    # Long titles would overflow the glass panel, so the display sizes step
    # down with length instead of wrapping past the frame.
    def tier(text, table, default):
        n = len(text or "")
        for limit, size in table:
            if n <= limit:
                return size
        return default

    role_size = args.role_size or tier(args.role, ((16, 124), (24, 106), (34, 92)), 78)
    ar_size = args.ar_size or 54
    hotel_size = tier(args.hotel, ((26, 68), (34, 60)), 52)
    fields = {
        "CITY_EN": args.city,
        "EYEBROW_EN": args.eyebrow or ("Now hiring · %s" % args.city),
        "AR_EYEBROW": args.ar_eyebrow or "وظيفة جديدة في الضيافة",
        "AR_LINE": args.ar_line or ("مطلوب للعمل في " + args.city_ar),
        "ROLE_EN": args.role,
        "ROLE_SIZE": role_size,
        "AR_SIZE": ar_size,
        "HOTEL": args.hotel,
        "HOTEL_SIZE": hotel_size,
        "CITY_LINE": args.city_line or ("%s · %s" % (args.city, args.country)),
        "META_TYPE": args.employment_type,
        "POSTED": args.posted,
        "META_CTA": args.cta,
        "BAND": args.band,
    }
    for key, value in fields.items():
        html = html.replace("{{%s}}" % key, str(value))
    left = re.findall(r"\{\{[A-Z_]+\}\}", html)
    if left:
        sys.exit("unfilled tokens: %s" % ", ".join(sorted(set(left))))
    return html

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--role", required=True)
    p.add_argument("--hotel", required=True)
    p.add_argument("--city", required=True)
    p.add_argument("--city-ar", default="القاهرة")
    p.add_argument("--country", default="Egypt")
    p.add_argument("--posted", required=True)
    p.add_argument("--employment-type", default="Full-time")
    p.add_argument("--cta", default="Apply on the hotel careers page")
    p.add_argument("--band", default="#8C1D18")
    p.add_argument("--eyebrow")
    p.add_argument("--city-line")
    p.add_argument("--ar-eyebrow")
    p.add_argument("--ar-line")
    p.add_argument("--role-size", type=int)
    p.add_argument("--ar-size", type=int)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    html = build(a)
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as fh:
        fh.write(html)
        path = fh.name
    subprocess.run(["google-chrome", "--headless", "--disable-gpu", "--no-sandbox",
                    "--hide-scrollbars", "--window-size=1080,1350",
                    "--screenshot=" + a.out, "--virtual-time-budget=3000",
                    "file://" + path], check=True, capture_output=True)
    os.unlink(path)
    print(a.out)

if __name__ == "__main__":
    main()
