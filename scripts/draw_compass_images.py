# Draws the compass arrow images in targets/AIS/public used by the watchlist screen,
# one for each of the 16 WATCH_n_COMPASS points and one for N/A. Run from the repo root:
#   uv run --no-project --with pillow python scripts/draw_compass_images.py

import math

from PIL import Image, ImageDraw


OUT = "targets/AIS/public"
SIZE = 64
# Drawn larger and scaled down for smooth edges
SCALE = 4
CANVAS = SIZE * SCALE
CENTER = CANVAS / 2
RING = "#9ca3af"
ARROW = "#2563eb"
NORTH = "#ef4444"


def draw_ring() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    radius = CENTER - 3 * SCALE
    box = [CENTER - radius, CENTER - radius, CENTER + radius, CENTER + radius]
    draw.ellipse(box, outline=RING, width=2 * SCALE)
    north_tick = [
        (CENTER, CENTER - radius - 2 * SCALE),
        (CENTER - 4 * SCALE, CENTER - radius + 6 * SCALE),
        (CENTER + 4 * SCALE, CENTER - radius + 6 * SCALE),
    ]
    draw.polygon(north_tick, fill=NORTH)
    return image, draw


def save(image: Image.Image, name: str) -> None:
    image.resize((SIZE, SIZE), Image.Resampling.LANCZOS).save(f"{OUT}/{name}")


def main() -> None:
    for point in range(16):
        image, draw = draw_ring()
        bearing = math.radians(point * 22.5)

        def at(radius: float, offset: float = 0.0, bearing: float = bearing) -> tuple[float, float]:
            angle = bearing + offset
            return (CENTER + radius * math.sin(angle), CENTER - radius * math.cos(angle))

        length = CENTER - 10 * SCALE
        arrow = [
            at(length),
            at(length * 0.55, math.radians(150)),
            at(length * 0.25, math.pi),
            at(length * 0.55, math.radians(-150)),
        ]
        draw.polygon(arrow, fill=ARROW)
        save(image, f"compass_{point:02d}.png")

    image, draw = draw_ring()
    radius = 6 * SCALE
    draw.ellipse([CENTER - radius, CENTER - radius, CENTER + radius, CENTER + radius], fill=RING)
    save(image, "compass_na.png")


if __name__ == "__main__":
    main()
