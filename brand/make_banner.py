#!/usr/bin/env python3
"""Render a wide, short banner in the same brand system as the job card.

    python3 brand/make_banner.py --eyebrow "Welcome" --head "أهلاً بيك في Egypt Hospitality" --out /tmp/banner.png

Banners are for messages that carry buttons: the picture stays short so the
buttons sit right under it instead of below a tall card.
"""
import argparse, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--eyebrow", default="Egypt Hospitality")
    p.add_argument("--head", required=True)
    p.add_argument("--sub", default="")
    p.add_argument("--band", default="#8C1D18")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    html = open(os.path.join(HERE, "card-banner.html"), encoding="utf-8").read()
    for name in sorted(os.listdir(HERE)):
        if name.endswith(".ttf"):
            html = html.replace('url("%s")' % name, 'url("file://%s/%s")' % (HERE, name))
    html = html.replace('src="logo-base.png"', 'src="file://%s/logo-base.png"' % HERE)
    head = a.head
    sub = a.sub
    size = 54 if len(head) <= 30 else 46 if len(head) <= 48 else 38
    sub_size = 46 if len(sub) <= 30 else 38 if len(sub) <= 48 else 32
    html = (html.replace("{{HEAD_SIZE}}", str(size))
                .replace("{{EYEBROW}}", a.eyebrow)
                .replace("{{HEAD}}", head)
                .replace("{{SUB}}", sub)
                .replace("{{SUB_SIZE}}", str(sub_size))
                .replace("{{BAND}}", a.band))
    left = [t for t in ("{{HEAD}}", "{{SUB}}", "{{EYEBROW}}", "{{BAND}}", "{{HEAD_SIZE}}", "{{SUB_SIZE}}") if t in html]
    if left:
        sys.exit("unfilled tokens: %s" % left)
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as fh:
        fh.write(html); path = fh.name
    subprocess.run(["google-chrome", "--headless", "--disable-gpu", "--no-sandbox",
                    "--hide-scrollbars", "--window-size=1080,620",
                    "--screenshot=" + a.out, "--virtual-time-budget=3000",
                    "file://" + path], check=True, capture_output=True)
    os.unlink(path)
    print(a.out)

if __name__ == "__main__":
    main()
