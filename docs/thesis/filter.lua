-- What the thesis needs beyond pandoc's defaults (build.sh).

local function styled(name, block) return pandoc.Div({block}, {["custom-style"] = name}) end

function Para(p)
  local e, one = p.content[1], #p.content == 1
  -- *Table 3.1: ...*, *Figure 3.1: ...*, *Listing 4.1: ...*: the styles the lists of tables and figures are collected from
  if one and e.t == "Emph" then
    local text = pandoc.utils.stringify(e)
    local kind = text:match("^(%a+) [%dA-Z]+%.%d+[:.]")
    if kind == "Table" or kind == "Figure" or kind == "Listing" then
      local last = e.content[#e.content]  -- one sentence: no full stop
      if last.t == "Str" and not text:find("%. ") then last.text = last.text:gsub("%.$", "") end
      return styled(kind .. " Caption", pandoc.Para(e.content))
    end
  end
  if one and e.t == "Image" then return styled("Captioned Figure", p) end
  if one and e.t == "Strong" then return styled("Run-in Heading", p) end  -- stays with what follows
  -- "[7] J. Desgats, ...": an entry of the reference list, with a hanging indent
  if e.t == "Str" and e.text:match("^%[%d+%]$") and p.content[2] and p.content[2].t == "Space" then
    p.content[2] = pandoc.RawInline("openxml", "<w:r><w:tab/></w:r>")
    return styled("Bibliography", p)
  end
end

-- `code` in a sentence has its own size; the listings keep pandoc's "Verbatim Char", smaller, so that 80 characters fit
function Code(c) return pandoc.Span({pandoc.Str(c.text)}, {["custom-style"] = "Inline Code"}) end

-- a number stays on the line of its unit
local units = {ms = 1, ["µs"] = 1, ns = 1, s = 1, MB = 1, MiB = 1, GB = 1, KB = 1}
function Inlines(l)
  for i = 2, #l - 1 do
    if (l[i].t == "Space" or l[i].t == "SoftBreak") and l[i - 1].t == "Str" and l[i + 1].t == "Str"
        and l[i - 1].text:match("%d$") and units[l[i + 1].text:gsub("[%.,;:%)]+$", "")] then
      l[i] = pandoc.Str("\u{a0}")
    end
  end
  return l
end

-- columns as wide as their text asks for, not all equal; a little room below
function Table(t)
  for _, c in ipairs(t.colspecs) do c[2] = nil end
  return {t, pandoc.RawBlock("openxml", '<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="160" w:lineRule="exact"/></w:pPr></w:p>')}
end

-- links to files of the repository work from the PDF too
function Link(l)
  if l.target:match("^#") or l.target:match("^%a+:") then return end
  local path = l.target:gsub("^%.%./%.%./", ""):gsub("^%.%./", "docs/")
  if path == l.target then path = "docs/thesis/" .. path end
  l.target = "https://github.com/kine1606/distributed-rate-limiter/blob/main/" .. path
  return l
end
