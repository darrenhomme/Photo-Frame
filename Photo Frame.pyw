#!/usr/bin/env python3
Version = "Photoframe 1.7"

import glob
import os
import random
import shutil
import subprocess
import time
from sys import exit

import pygame

# Pillow is used for loading so photos are rotated per their EXIF tag.
try:
    from PIL import Image, ImageOps
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False
    print("Pillow not installed: EXIF rotation disabled")

# HEIC support: pillow-heif if installed, otherwise the heif-convert tool
# (sudo apt install libheif-examples), otherwise HEIC files are skipped.
HAVE_HEIF = False
if HAVE_PIL:
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
        HAVE_HEIF = True
    except ImportError:
        pass
HEIF_CONVERT = None if HAVE_HEIF else shutil.which("heif-convert")
HEIF_TMP = "/tmp/photoframe_heic.jpg"
HEIF_EXTS = (".HEIC", ".HEIF")
if not HAVE_HEIF and not HEIF_CONVERT:
    print("No HEIC support (install libheif-examples): HEIC files will be skipped")

# ---------------------------------------------------------------- settings
DIRECTORY = "/home/pi/Pictures/"
CONTROL_FILE = "/home/pi/UpdatePhotoFrame.txt"
SECONDS_PER_PHOTO = 30
TICK = 0.125                     # seconds between checks
MAX_FILE_MB = 80
BG_ALPHA = 20                    # faint blown-up background (0-255)

EXTS = (".JPG", ".JPEG", ".PNG", ".TIF", ".TIFF")
if HAVE_HEIF or HEIF_CONVERT:
    EXTS += HEIF_EXTS

# ------------------------------------------------------------------ setup
pygame.init()
screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
pygame.mouse.set_visible(False)
SCREEN_W = pygame.display.Info().current_w
SCREEN_H = pygame.display.Info().current_h

# pygame 2.1.3+ calls it frombytes; older versions call it fromstring
_frombytes = getattr(pygame.image, "frombytes", None) or pygame.image.fromstring


def quit_frame():
    pygame.quit()
    exit()


def exif_upright(im):
    """Rotate/flip a Pillow image per its EXIF Orientation tag.
    Uses ImageOps.exif_transpose on Pillow 6+, a manual fallback on older Pillow."""
    if hasattr(ImageOps, "exif_transpose"):
        return ImageOps.exif_transpose(im)
    try:
        orientation = (im._getexif() or {}).get(0x0112, 1)
    except Exception:
        orientation = 1                            # no EXIF (e.g. PNG)
    method = {
        2: Image.FLIP_LEFT_RIGHT,
        3: Image.ROTATE_180,
        4: Image.FLIP_TOP_BOTTOM,
        5: Image.TRANSPOSE,
        6: Image.ROTATE_270,
        7: Image.TRANSVERSE,
        8: Image.ROTATE_90,
    }.get(orientation)
    return im.transpose(method) if method is not None else im


def _remove_heif_tmp():
    for f in glob.glob("/tmp/photoframe_heic*.jpg"):
        try:
            os.remove(f)
        except OSError:
            pass


def _load_surface(path, rotate=True):
    """Read an image file into a pygame Surface (upright if rotate=True)."""
    if HAVE_PIL:
        with Image.open(path) as im:
            if rotate:
                im = exif_upright(im)              # apply camera rotation
            im = im.convert("RGB")
            return _frombytes(im.tobytes(), im.size, "RGB")
    return pygame.image.load(path)


def _load_heic_via_convert(path):
    """Decode a HEIC with heif-convert into a temp JPG and load that.
    libheif applies the HEIC's own rotation while decoding, so the JPG
    is already upright and isn't rotated again."""
    _remove_heif_tmp()
    try:
        result = subprocess.run([HEIF_CONVERT, path, HEIF_TMP],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                timeout=120)
        # A file holding several images is written as name-1.jpg, name-2.jpg...
        outputs = sorted(glob.glob("/tmp/photoframe_heic*.jpg"))
        if not outputs:
            msg = result.stderr.decode(errors="replace").strip()
            raise RuntimeError(msg or "heif-convert failed")
        out = HEIF_TMP if HEIF_TMP in outputs else outputs[0]
        return _load_surface(out, rotate=False)
    finally:
        _remove_heif_tmp()


def load_image(path):
    """Load a photo upright as a pygame Surface, or return None on failure."""
    try:
        if HEIF_CONVERT and path.upper().endswith(HEIF_EXTS):
            surface = _load_heic_via_convert(path)
        else:
            surface = _load_surface(path)
        # smoothscale needs 24/32-bit. Don't use .convert(): on the console
        # framebuffer the display may be 16-bit, and convert() would match it.
        if surface.get_bitsize() not in (24, 32):
            rgb = pygame.Surface(surface.get_size(), 0, 32)
            rgb.blit(surface, (0, 0))
            surface = rgb
        return surface
    except Exception as e:
        print(f"Skipping {path}: {e}")
        return None


def update_screen(picture_file):
    """Draw a photo. Returns True if shown, False if it couldn't be loaded."""
    image = load_image(picture_file)
    if image is None:
        return False

    img_w, img_h = image.get_size()
    # Fit inside the screen without distorting the photo.
    scale = min(SCREEN_W / img_w, SCREEN_H / img_h)
    width, height = max(1, int(img_w * scale)), max(1, int(img_h * scale))

    screen.fill((0, 0, 0))

    # Faint, enlarged copy behind the photo to fill the empty bars.
    bg = pygame.transform.smoothscale(image, (SCREEN_W * 2, SCREEN_H * 2))
    bg.set_alpha(BG_ALPHA)
    screen.blit(bg, (-SCREEN_W // 2, -SCREEN_H // 2))

    photo = pygame.transform.smoothscale(image, (width, height))
    screen.blit(photo, ((SCREEN_W - width) // 2, (SCREEN_H - height) // 2))

    pygame.display.update()
    return True


def list_pictures():
    pictures = []
    try:
        names = os.listdir(DIRECTORY)
    except OSError as e:
        print(f"Can't read {DIRECTORY}: {e}")
        return pictures
    for name in names:
        path = os.path.join(DIRECTORY, name)
        if not name.upper().endswith(EXTS) or not os.path.isfile(path):
            continue
        try:
            if os.path.getsize(path) / 1_000_000 < MAX_FILE_MB:
                pictures.append(path)
        except OSError:
            pass                                   # removed while listing
    random.SystemRandom().shuffle(pictures)        # OS entropy, not a seeded PRNG
    return pictures


def clear_control_file():
    try:
        open(CONTROL_FILE, "w").close()
    except OSError as e:
        print(f"Can't clear {CONTROL_FILE}: {e}")


def read_control_file():
    try:
        with open(CONTROL_FILE) as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""
    except OSError as e:
        print(f"Can't read {CONTROL_FILE}: {e}")
        return ""


def check_events():
    """Return True if the user clicked to skip. Exits on Esc/Q/window close."""
    skip = False
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            quit_frame()
        elif event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_q):
            quit_frame()
        elif event.type == pygame.MOUSEBUTTONUP:
            skip = True
    return skip


def check_control():
    """Handle 'exit' or a requested picture path in the control file.
    Returns True if a requested picture was shown (restart the timer)."""
    cmd = read_control_file()
    if not cmd:
        return False
    if "exit" in cmd:
        clear_control_file()
        quit_frame()
    if cmd.startswith(DIRECTORY):
        clear_control_file()
        return update_screen(cmd)
    return False


def wait(seconds):
    """Wait for a photo's time slot, staying responsive to clicks and commands."""
    ticks = int(seconds / TICK)
    i = 0
    while i < ticks:
        if check_events():
            return
        if check_control():
            i = 0                                  # requested photo gets a full slot
            continue
        time.sleep(TICK)
        i += 1


def main():
    while True:
        pictures = list_pictures()
        if not pictures:
            wait(5)                                # nothing to show; avoid busy loop
            continue
        shown = 0
        for picture in pictures:
            if update_screen(picture):
                shown += 1
                wait(SECONDS_PER_PHOTO)
        if shown == 0:
            wait(5)                                # every file failed; don't spin


if __name__ == "__main__":
    main()
