#!/usr/bin/env bash
# Assembles the thesis (front matter, Chapters 1 to 6, references, appendix) into docs/thesis/thesis.docx; the
# joined Markdown goes to build/thesis.md.
# reference.docx holds the university's format (Appendix 2 of its thesis rules) as Word styles, a new page for each
# chapter included, filter.lua what pandoc needs to use them, front_matter.md the covers and the lists.
#   docs/thesis/build.sh     env: PANDOC=pandoc  WORD=0 (no Word pass: the contents stay empty, no PDF)
set -euo pipefail
cd "$(dirname "$0")"
pandoc=${PANDOC:-pandoc}
mkdir -p build
for f in front_matter.md ch1_introduction.md ch2_background.md ch3_design.md ch4_implementation.md ch5_evaluation.md \
  ch6_conclusion.md references.md appendix_installation.md; do
  cat "$f"
  echo
done >build/thesis.md
# the chapters start lists right under a sentence, as GitHub renders them
"$pandoc" build/thesis.md -f markdown+lists_without_preceding_blankline-implicit_figures --resource-path=. \
  --lua-filter=filter.lua --reference-doc=reference.docx -o thesis.docx
echo "thesis.docx ($(du -h thesis.docx | cut -f1))"
# Word (Windows, through WSL) fills the contents and the lists of figures and tables, and exports the PDF
if [ "${WORD:-1}" != 0 ] && command -v powershell.exe >/dev/null; then
  win=/mnt/c/Users/Public
  cp thesis.docx word_export.ps1 "$win/"
  timeout 300 powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\Users\Public\word_export.ps1' \
    -Docx 'C:\Users\Public\thesis.docx' -Pdf 'C:\Users\Public\thesis.pdf' | tr -d '\r'
  mv "$win/thesis.docx" "$win/thesis.pdf" .
  rm -f "$win/word_export.ps1"
  echo "thesis.pdf ($(du -h thesis.pdf | cut -f1))"
fi
