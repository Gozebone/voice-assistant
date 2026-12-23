#let palette = if deck.theme == "talk" {
  (bg: rgb("#0b1220"), fg: rgb("#f8fafc"), muted: rgb("#94a3b8"), accent: rgb("#38bdf8"), panel: rgb("#172033"))
} else if deck.theme == "lecture" {
  (bg: rgb("#ffffff"), fg: rgb("#111827"), muted: rgb("#4b5563"), accent: rgb("#1d4ed8"), panel: rgb("#eff6ff"))
} else {
  (bg: rgb("#ffffff"), fg: rgb("#102a2a"), muted: rgb("#475569"), accent: rgb("#0f766e"), panel: rgb("#f0fdfa"))
}
#let base-size = if deck.theme == "lecture" { 16pt } else if deck.theme == "talk" { 19pt } else { 17pt }
#let labels = if deck.language == "en" { (sources: "References", slide: "Slide") } else { (sources: "Источники", slide: "Слайд") }
#set page(width: 25.4cm, height: 14.2875cm, margin: 1.25cm, fill: palette.bg)
#set text(font: "Libertinus Serif", size: base-size, fill: palette.fg, lang: if deck.language == "en" { "en" } else { "ru" })
#set par(leading: 0.72em)
#let slide-title(t) = if t != "" { text(size: 1.55em, weight: "bold", fill: palette.accent)[#t] }
#let page-head(idx, title) = {
  grid(columns: (1fr, auto), align(left)[#slide-title(title)], text(size: 0.65em, fill: palette.muted)[#idx])
  v(0.35cm)
}
#let bullet-list(items) = {
  for item in items {
    grid(columns: (0.45cm, 1fr), text(fill: palette.accent, weight: "bold")[•], [#item])
    v(0.22cm)
  }
}
#let render-side(side) = {
  if side.at("heading", default: "") != "" { text(weight: "bold", fill: palette.accent)[#side.heading]; v(0.25cm) }
  if side.at("bullets", default: ()) != () { bullet-list(side.bullets) }
  if side.at("text", default: "") != "" { side.text }
}
#let render-slide(i, s) = {
  let st = s.type
  if st == "title" {
    page(margin: 0cm, fill: palette.accent)[
      #align(center + horizon)[
        #block(width: 88%)[
          #text(size: 2.5em, weight: "bold", fill: white)[#s.title]
          #v(0.4cm)
          #if s.at("subtitle", default: "") != "" { text(size: 1.35em, fill: white)[#s.subtitle] }
          #v(1.0cm)
          #if s.at("author", default: "") != "" { text(size: 0.95em, fill: white)[#s.author] }
        ]
      ]
    ]
  } else if st == "section" {
    page(margin: 1.4cm, fill: palette.panel)[
      #align(center + horizon)[
        #block(width: 88%)[
          #text(size: 2.1em, weight: "bold", fill: palette.accent)[#s.title]
          #v(0.35cm)
          #if s.at("subtitle", default: "") != "" { text(size: 1.15em, fill: palette.muted)[#s.subtitle] }
        ]
      ]
    ]
  } else if st == "quote" {
    page(margin: 1.25cm, fill: palette.bg)[
      #page-head(i, s.at("title", default: ""))
      #block(inset: (left: 0.6cm), stroke: (left: 2pt + palette.accent))[
        #text(size: 1.45em, style: "italic")[#s.text]
      ]
      #if s.at("source", default: "") != "" { v(0.4cm); align(right, text(fill: palette.muted)[— #s.source]) }
    ]
  } else if st == "bullets" {
    page(margin: 1.25cm, fill: palette.bg)[
      #page-head(i, s.at("title", default: ""))
      #bullet-list(s.at("bullets", default: ()))
    ]
  } else if st == "two_column" {
    page(margin: 1.25cm, fill: palette.bg)[
      #page-head(i, s.at("title", default: ""))
      #grid(columns: (1fr, 1fr), column-gutter: 0.8cm,
        block(fill: palette.panel, inset: 0.35cm, radius: 3pt)[#render-side(s.left)],
        block(fill: palette.panel, inset: 0.35cm, radius: 3pt)[#render-side(s.right)]
      )
    ]
  } else if st == "image" {
    page(margin: 1.25cm, fill: palette.bg)[
      #page-head(i, s.at("title", default: ""))
      #align(center)[#image("assets/" + s.asset, width: 82%, height: 8.3cm, fit: "contain")]
      #if s.at("caption", default: "") != "" { v(0.25cm); align(center, text(size: 0.8em, fill: palette.muted)[#s.caption]) }
    ]
  } else if st == "table" or st == "evidence_table" {
    let cols = s.at("columns", default: ())
    let rows = s.at("rows", default: ())
    page(margin: 1.25cm, fill: palette.bg)[
      #page-head(i, s.at("title", default: ""))
      #text(size: 0.72em)[
        #table(columns: cols.len(), stroke: 0.5pt + palette.muted, inset: 5pt,
          fill: (_, row) => if row == 0 { palette.panel } else { none },
          ..cols.map(c => text(weight: "bold")[#c]),
          ..rows.flatten().map(c => [#c])
        )
      ]
    ]
  } else if st == "code" {
    page(margin: 1.25cm, fill: palette.bg)[
      #page-head(i, s.at("title", default: ""))
      #raw(block: true, lang: s.at("lang", default: "text"), s.code)
    ]
  } else if st == "math" {
    page(margin: 1.25cm, fill: palette.bg)[
      #page-head(i, s.at("title", default: ""))
      #align(center)[
        #block(inset: 0.4cm)[#math.equation(block: true, eval(s.formula, mode: "math"))]
      ]
      #if s.at("explanation", default: "") != "" { v(0.4cm); text(size: 0.95em)[#s.explanation] }
    ]
  } else if st == "references" {
    page(margin: 1.25cm, fill: palette.bg)[
      #page-head(i, s.at("title", default: labels.sources))
      #set text(size: 0.82em)
      #bullet-list(s.at("items", default: ()))
    ]
  } else {
    page(margin: 1.25cm, fill: palette.bg)[
      #page-head(i, s.at("title", default: ""))
      #align(center + horizon)[#text(size: 1.8em, weight: "bold", fill: palette.accent)[#s.at("text", default: s.at("title", default: ""))]]
      #if s.at("subtitle", default: "") != "" { align(center, text(fill: palette.muted)[#s.subtitle]) }
    ]
  }
}
#for (i, s) in deck.slides.enumerate() {
  render-slide(i, s)
}
