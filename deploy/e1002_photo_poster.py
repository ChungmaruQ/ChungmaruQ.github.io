"""Render the E1002 photo card with precomposed one-bit type."""

import argparse
from hashlib import sha256
from io import BytesIO
from datetime import date as Date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

if __package__:
    from .e1002_photo_dither import FRAME_SIZE, convert
else:
    from e1002_photo_dither import FRAME_SIZE, convert


MAC_FONTS = Path("/System/Library/Fonts")
DEFAULT_FACES = {
    "latin": (MAC_FONTS / "Avenir Next.ttc", 2),
    "korean": (MAC_FONTS / "AppleSDGothicNeo.ttc", 4),
    "korean-bold": (MAC_FONTS / "AppleSDGothicNeo.ttc", 6),
    "serif": (MAC_FONTS / "Supplemental/Baskerville.ttc", 4),
}
LINUX_FONTS = Path("/usr/share/fonts")
LINUX_FACES = {
    "latin": (
        (LINUX_FONTS / "truetype/liberation2/LiberationSans-Bold.ttf", 0),
        (LINUX_FONTS / "truetype/liberation/LiberationSans-Bold.ttf", 0),
        (LINUX_FONTS / "truetype/dejavu/DejaVuSans-Bold.ttf", 0),
    ),
    "korean": (
        (LINUX_FONTS / "opentype/noto/NotoSansCJK-Regular.ttc", 1),  # Korean face
        (LINUX_FONTS / "truetype/nanum/NanumGothic.ttf", 0),
    ),
    "korean-bold": (
        (LINUX_FONTS / "opentype/noto/NotoSansCJK-Bold.ttc", 1),  # Korean face
        (LINUX_FONTS / "truetype/nanum/NanumGothicBold.ttf", 0),
    ),
    "serif": (
        (LINUX_FONTS / "truetype/liberation2/LiberationSerif-Bold.ttf", 0),
        (LINUX_FONTS / "truetype/liberation/LiberationSerif-Bold.ttf", 0),
        (LINUX_FONTS / "truetype/dejavu/DejaVuSerif-Bold.ttf", 0),
    ),
}
BADGE_MARKER = (0x20F8, 0x7A43, 0xE59C, 0x631B)


def _preferred_faces(overrides):
    faces = dict(overrides or {})
    for role, mac_face in DEFAULT_FACES.items():
        if role not in faces:
            candidates = (mac_face, *LINUX_FACES[role])
            faces[role] = next((face for face in candidates if face[0].is_file()), mac_face)
    return faces


def _load_font(faces, role, size):
    path, index = faces[role]
    try:
        return ImageFont.truetype(str(path), size, index=index)
    except OSError as error:
        raise ValueError(f"Could not load {role} font {path} (face {index}).") from error


def _fitting_font(faces, role, lines, preferred_size, minimum_size, available_width):
    for size in range(preferred_size, minimum_size - 1, -1):
        font = _load_font(faces, role, size)
        if all(font.getbbox(line, anchor="ls")[2] <= available_width for line in lines):
            return size, font
    raise ValueError(f"The {role} text does not fit the card at {minimum_size} pixels or larger.")


def _draw_binary_line(frame, position, text, font, threshold):
    left, top, right, bottom = font.getbbox(text, anchor="ls")
    x, baseline = position
    bounds = (x + left, baseline + top, x + right, baseline + bottom)
    if not (27 <= bounds[0] < bounds[2] <= 270 and 30 <= bounds[1] < bounds[3] <= 444):
        raise ValueError(f"{text!r} does not fit the approved card.")
    if position == (35, 49) and bounds[2] >= 198:
        raise ValueError("The name font overlaps the battery badge marker.")
    mask = Image.new("L", (right - left, bottom - top))
    ImageDraw.Draw(mask).text((-left, -top), text, font=font, fill=255, anchor="ls")
    frame.paste((0, 0, 0), bounds, mask.point([0] * threshold + [255] * (256 - threshold)))


ABSENCE_ART = Path(__file__).with_name("e1002-art") / "absence-silkscreen.png"
ABSENCE_SHA256 = "a932d7f415f3b94e79892aab8cb2093449f83ea8902668444ab297467e970d53"


def _absence_background():
    # This approved raster is already in the display palette. Do not quantize twice.
    data = ABSENCE_ART.read_bytes()
    if sha256(data).hexdigest() != ABSENCE_SHA256:
        raise ValueError("Unexpected E1002 absence artwork.")
    with Image.open(BytesIO(data)) as artwork:
        if artwork.format != "PNG" or artwork.mode != "RGB" or artwork.size != FRAME_SIZE:
            raise ValueError("Expected an 800x480 RGB absence PNG.")
        return artwork.copy()


def regular_hours(image_date):
    """Use the date printed on the Seoul frame, including evening outlooks."""
    day = Date.fromisoformat(image_date) if isinstance(image_date, str) else image_date
    if type(day) is not Date or (isinstance(image_date, str) and image_date != day.isoformat()):
        raise ValueError("image_date must be a calendar date or YYYY-MM-DD.")
    end = "16:00" if Date(2026, 12, 15) <= day <= Date(2027, 2, 28) else "18:00"
    return f"09:30–12:00 / 13:00–{end}"


def render(photo, *, date, image_date, title, notice, outlook=None, faces=None):
    """Return an 800×480 device PNG frame with room for the live battery badge."""
    if any(isinstance(lines, str) or len(lines) != 2 for lines in (title, notice)):
        raise ValueError("The title and notice each need two lines.")
    lines = (date, *title, *notice) if outlook is None else (date, *title, *notice, outlook)
    if any(not line.strip() or line.splitlines() != [line] for line in lines):
        raise ValueError("Each text field must contain one nonempty line.")

    faces = _preferred_faces(faces)
    name = "Prof. Hyunwoo Kim"
    hours = regular_hours(image_date)
    name_size, name_font = _fitting_font(faces, "latin", (name,), 17, 15, 162)
    hours_size, hours_font = _fitting_font(faces, "latin", (hours,), 16, 14, 231)
    title_size, heading = _fitting_font(faces, "serif", title, 67, 48, 233)
    notice_baselines = (285, 312) if outlook is None else (275, 299)
    notice_size, notice_font = _fitting_font(
        faces, "korean-bold", notice, 21 if outlook is None else 19, 17, 231
    )
    fonts = {
        ("latin", name_size): name_font,
        ("latin", hours_size): hours_font,
        ("serif", title_size): heading,
        ("korean-bold", notice_size): notice_font,
    }
    entries = [
        ((35, 49), name, "latin", name_size, 112),
        ((39, 76), date, "korean", 17, 112),
        ((37, 175), title[0], "serif", title_size, 127),
        ((37, 238), title[1], "serif", title_size, 127),
        ((39, notice_baselines[0]), notice[0], "korean-bold", notice_size, 116),
        ((39, notice_baselines[1]), notice[1], "korean-bold", notice_size, 116),
        ((39, 357), "정규 방문 시간", "korean-bold", 16, 112),
        ((39, 384), hours, "latin", hours_size, 112),
        ((39, 414), "긴급 문의 534호", "korean-bold", 17, 112),
        ((39, 440), "생약학연구실", "korean", 16, 112),
    ]
    if outlook is not None:
        outlook_size, outlook_font = _fitting_font(faces, "korean", (outlook,), 15, 13, 231)
        fonts["korean", outlook_size] = outlook_font
        entries.append(((39, 322), outlook, "korean", outlook_size, 112))

    for _, _, role, size, _ in entries:
        if (role, size) not in fonts:
            fonts[role, size] = _load_font(faces, role, size)

    frame = _absence_background() if tuple(title) == ("Out of", "Office") else convert(photo)
    if frame.size != FRAME_SIZE or frame.mode != "RGB":
        raise ValueError("The photo converter must return an 800×480 RGB image.")
    draw = ImageDraw.Draw(frame)
    draw.rounded_rectangle((16, 20, 287, 459), radius=24, fill="white")
    draw.line((39, 96, 260, 96), fill="black")
    draw.rectangle((40, 111, 64, 112), fill=(188, 47, 32))
    draw.line((39, 332, 260, 332), fill="black")
    for position, text, role, size, threshold in entries:
        _draw_binary_line(frame, position, text, fonts[role, size], threshold)

    # These exact RGB565 pixels select the photo layout. The firmware covers the marker.
    for x, value in enumerate(BADGE_MARKER, start=198):
        frame.putpixel((x, 46), ((value >> 11) << 3, ((value >> 5) & 63) << 2, (value & 31) << 3))
    return frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--date", required=True)
    parser.add_argument("--image-date", required=True, metavar="YYYY-MM-DD")
    parser.add_argument("--title", required=True, nargs=2, metavar=("FIRST", "SECOND"))
    parser.add_argument("--notice", required=True, nargs=2, metavar=("FIRST", "SECOND"))
    parser.add_argument("--outlook", help="An optional third line of publicly displayable guidance.")
    parser.add_argument("--font", action="append", nargs=3, metavar=("ROLE", "PATH", "INDEX"),
                        default=[], help="Override a font face for " + ", ".join(DEFAULT_FACES))
    args = parser.parse_args()
    faces = {}
    for role, path, raw_index in args.font:
        if role not in DEFAULT_FACES or not raw_index.isdecimal():
            parser.error("--font needs a supported role and non-negative face index")
        faces[role] = (Path(path), int(raw_index))
    try:
        with Image.open(args.source) as photo:
            render(photo, date=args.date, image_date=args.image_date, title=args.title, notice=args.notice,
                   outlook=args.outlook, faces=faces).save(
                args.destination, format="PNG"
            )
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
