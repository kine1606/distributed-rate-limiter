#!/usr/bin/env bash
# Draws the thesis's UML figures from the .puml files here. 12 px text prints at 9 pt, as long as the figure
# is no wider than the text (15.5 cm, 1757 px).
# Needs PlantUML, Graphviz and Pillow:  PLANTUML="java -jar plantuml.jar" docs/thesis/figures/uml/render.sh
set -euo pipefail
cd "$(dirname "$0")"
${PLANTUML:-plantuml} -charset UTF-8 -tpng ./*.puml
python3 - ./*.png <<'PY'
import sys
from PIL import Image
for f in sys.argv[1:]:
    im = Image.open(f).convert("L")
    im.save(f, dpi=(288, 288), optimize=True)
    print(f"{f[2:]:24} {im.width / 288 * 2.54:5.1f} x {im.height / 288 * 2.54:4.1f} cm")
PY
