#!/usr/bin/env python3
"""Records the four-beat tour as PNG frames, then an MP4 and a GIF with ffmpeg.

    demo/viz/record.py --out DIR [--root demo/.root] [--exograph <bin>] [--chrome <path>]
                       [--fps 15] [--gif-fps 15] [--beats 1,2,3,4] [--size 1280x720] [--gif-width 0]

It copies the root to DIR/root first, because beat 3 makes a real write (step 3c of
demo/scenario/beats.json, through the tap). It starts server.py in record mode on that
copy and opens ?record=1 in headless Chrome. The page steps a fixed clock frame by
frame and posts each frame to the server, which writes DIR/frames/frame-NNNNN.png.
When the page is done, ffmpeg (if on PATH) makes DIR/tour.mp4 and DIR/tour.gif.
The frames are exact: flows are functions of the clock, so a frame does not depend on
how fast the machine draws. Python standard library only; Chrome and ffmpeg are
external programs.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
from check import find_chrome  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--root", default=os.path.join(REPO, "demo", ".root"))
    ap.add_argument("--exograph", "--binary", dest="exograph", default=os.environ.get("EXOGRAPH_BINARY") or
                    os.path.join(REPO, "rattle", "rust", "target", "release", "exograph"))
    ap.add_argument("--chrome")
    ap.add_argument("--fps", type=int, default=15)
    ap.add_argument("--beats", default="1,2,3,4")
    ap.add_argument("--size", default="1280x720", help="the frame, in CSS pixels")
    ap.add_argument("--gif-width", type=int, default=0, help="width of the GIF in pixels; 0 keeps the frame's own, so its words stay the size they were drawn")
    ap.add_argument("--window-chrome", type=int, default=87,
                    help="what a headless Chrome window is taller than its page; the window is opened this much taller than --size")
    ap.add_argument("--gif-fps", type=int, default=15, help="frames per second of the GIF (the MP4 keeps --fps)")
    ap.add_argument("--timeout", type=int, default=900, help="seconds to wait for the page")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    src = os.path.abspath(a.root)
    if not os.path.isfile(os.path.join(src, "exograph.toml")):
        sys.exit("record: %s is not a root; run demo/setup first" % src)
    chrome = find_chrome(a.chrome)
    if not chrome:
        sys.exit("record: no Chrome found; pass --chrome")
    root, frames = os.path.join(out, "root"), os.path.join(out, "frames")
    # A marker says record.py made this folder; root/ and frames/ are deleted only then.
    marker = os.path.join(out, ".exograph-viz-record")
    if any(os.path.lexists(d) for d in (root, frames)) and not os.path.isfile(marker):
        sys.exit("record: %s already holds root/ or frames/ that record.py did not make; pass another --out" % out)
    for d in (root, frames):
        if os.path.lexists(d):
            shutil.rmtree(d)
    os.makedirs(out, exist_ok=True)
    open(marker, "w").close()
    shutil.copytree(src, root, symlinks=True, ignore=shutil.ignore_patterns("viz"))
    port_file = os.path.join(out, "port")
    if os.path.exists(port_file):
        os.remove(port_file)
    log = open(os.path.join(out, "server.log"), "w")
    srv = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py"), "--root", root, "--exograph",
                            os.path.abspath(a.exograph), "--port", "0", "--port-file", port_file, "--record", frames],
                           stdout=log, stderr=subprocess.STDOUT)
    chrome_proc = None
    t0 = time.time()
    try:
        while not (os.path.exists(port_file) and open(port_file).read().strip()):
            if srv.poll() is not None or time.time() - t0 > 60:
                sys.exit("record: the server did not start; see %s" % log.name)
            time.sleep(0.05)
        port = open(port_file).read().strip()
        url = "http://127.0.0.1:%s/?record=1&fps=%d&beats=%s" % (port, a.fps, a.beats)
        w, h = a.size.split("x")
        prof = os.path.join(out, "chrome")
        sandbox = ["--no-sandbox"] if os.environ.get("CI") or (hasattr(os, "geteuid") and os.geteuid() == 0) else []
        chrome_proc = subprocess.Popen([chrome, "--headless=new", "--hide-scrollbars", "--no-first-run"] + sandbox + [
                                        "--user-data-dir=" + prof, "--window-size=%s,%d" % (w, int(h) + a.window_chrome),
                                        "--force-device-scale-factor=1", "--enable-logging=stderr", "--v=0", url],
                                       stdout=subprocess.DEVNULL, stderr=open(os.path.join(out, "chrome.log"), "w"))
        last, n = time.time(), 0
        while True:
            time.sleep(0.5)
            done = os.path.exists(os.path.join(frames, "done.json"))
            m = len([f for f in os.listdir(frames) if f.endswith(".png")]) if os.path.isdir(frames) else 0
            if m != n:
                n, last = m, time.time()
                print("\rrecord: %d frames" % n, end="", flush=True)
            if done:
                break
            if chrome_proc.poll() is not None:
                sys.exit("\nrecord: Chrome exited (%s) after %d frames; see %s" % (chrome_proc.returncode, n, os.path.join(out, "chrome.log")))
            if time.time() - last > 60 or time.time() - t0 > a.timeout:
                sys.exit("\nrecord: no new frame for 60 s (or past --timeout); %d frames in %s" % (n, frames))
        print("\rrecord: %d frames in %.0f s" % (n, time.time() - t0))
    finally:
        if chrome_proc:
            chrome_proc.terminate()
            chrome_proc.wait()
        srv.terminate()
        srv.wait()
        # (the Chrome profile is scratch: nothing of it is wanted once the frames are written)
        shutil.rmtree(os.path.join(out, "chrome"), ignore_errors=True)
        shutil.rmtree(root, ignore_errors=True)          # (the copy of the root the server ran on)
    ff = shutil.which("ffmpeg")
    if not ff:
        print("record: no ffmpeg on PATH; frames are in %s" % frames)
        return
    pat = os.path.join(frames, "frame-%05d.png")
    mp4, gif = os.path.join(out, "tour.mp4"), os.path.join(out, "tour.gif")
    subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", str(a.fps), "-i", pat, "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-crf", "18", mp4], check=True)
    # Even dimensions first: with an odd width ffmpeg's GIF encoder stops storing only the
    # changed rectangle, and the file grows about fifty times.
    subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", str(a.fps), "-i", pat, "-vf",
                    "crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0,fps=%d,scale=%s:-2:flags=lanczos,split[a][b];"
                    "[a]palettegen=max_colors=192:stats_mode=full[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle"
                    % (min(a.fps, a.gif_fps), a.gif_width or "iw"), gif], check=True)
    for p in (mp4, gif):
        print("record: %s (%.1f MB)" % (p, os.path.getsize(p) / 1e6))


if __name__ == "__main__":
    main()
