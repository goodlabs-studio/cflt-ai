-- pandoc Lua filter: WRITING.md §4 Markdown -> DESIGN.md §11.1 Word layout.
--   **EYEBROW** (caps) -> Eyebrow style, optional above the title and above state headings
--   # Title            -> document title (Title style)
--   first paragraph    -> metadata line (Metadata style)
--   ## 1. Section      -> Heading 1, ### 1.1 -> Heading 2
--   **Label** alone    -> run-in label (Label style)
--   ![..](png) + *Figure N. caption* -> figure at text width with that caption
--   tables             -> widths from content (cell styles are set by md2docx.py)
--   > **Lead:** text   -> callout (Block Text style, set in reference.docx)

local stringify = pandoc.utils.stringify
local TEXT_WIDTH_IN = 6.5

local function styled(blocks, style)
  return pandoc.Div(blocks, { ["custom-style"] = style })
end

-- Column widths proportional to text length, but never narrower than the column's longest word.
local CHAR_IN, PAD_IN = 0.078, 0.3
local function widths_for(tbl)
  local ncol = #tbl.colspecs
  local total, longest = {}, {}
  for c = 1, ncol do total[c] = 0; longest[c] = 0 end
  local function add_row(row)
    for c, cell in ipairs(row.cells) do
      if c <= ncol then
        local text = stringify(cell.contents)
        total[c] = total[c] + math.min(#text, 300)
        for word in text:gmatch("%S+") do longest[c] = math.max(longest[c], #word) end
      end
    end
  end
  for _, row in ipairs(tbl.head.rows) do add_row(row) end
  for _, body in ipairs(tbl.bodies) do for _, row in ipairs(body.body) do add_row(row) end end
  local w, minw, sum = {}, {}, 0
  for c = 1, ncol do sum = sum + math.max(total[c], 1) end
  for c = 1, ncol do
    w[c] = math.max(total[c], 1) / sum
    minw[c] = math.min((longest[c] * CHAR_IN + PAD_IN) / TEXT_WIDTH_IN, 0.45)
  end
  -- Long unbreakable tokens (hostnames, commands) can ask for more than the page. Cap the
  -- minimums at 90% of the width together so the table never runs past the margin.
  local minsum = 0
  for c = 1, ncol do minsum = minsum + minw[c] end
  if minsum > 0.9 then for c = 1, ncol do minw[c] = minw[c] * 0.9 / minsum end end
  -- Raise narrow columns to their minimum and take the space from the others.
  for _ = 1, 5 do
    local fixed, free = 0, 0
    for c = 1, ncol do
      if w[c] <= minw[c] then w[c] = minw[c]; fixed = fixed + w[c] else free = free + w[c] end
    end
    if free <= 0 then break end
    local scale = (1 - fixed) / free
    for c = 1, ncol do if w[c] > minw[c] then w[c] = w[c] * scale end end
  end
  local wsum = 0
  for c = 1, ncol do wsum = wsum + w[c] end
  for c = 1, ncol do w[c] = w[c] / wsum end
  return w
end

local function caption_from(block)
  -- *Figure N. text* on its own line
  if block and block.t == "Para" and #block.content == 1 and block.content[1].t == "Emph" then
    local text = stringify(block.content[1])
    if text:match("^Figure %d+%.") then return block.content[1].content end
  end
  return nil
end

-- An image with its caption on the very next line (no blank line) arrives as one Para:
-- Image, SoftBreak, Emph("Figure N. ..."). Split it into a Figure plus the caption.
local function inline_figure(block)
  if block.t ~= "Para" then return nil end
  local c = block.content
  if #c == 3 and c[1].t == "Image" and (c[2].t == "SoftBreak" or c[2].t == "LineBreak") and c[3].t == "Emph" then
    local text = stringify(c[3])
    if text:match("^Figure %d+%.") then
      local fig = pandoc.Figure({ pandoc.Plain({ c[1] }) }, { long = { pandoc.Plain(c[3].content) } })
      return fig
    end
  end
  return nil
end

-- Eyebrow: a paragraph that is only bold, all-caps text ("**STATE 1 · STEADY STATE**").
local function is_eyebrow(block)
  if block and block.t == "Para" and #block.content == 1 and block.content[1].t == "Strong" then
    local text = stringify(block.content[1])
    return text:match("%u") ~= nil and text:match("%l") == nil
  end
  return false
end

local function full_width(fig)
  return fig:walk({
    Image = function(img)
      img.attributes.width = TEXT_WIDTH_IN .. "in"
      img.attributes.height = nil
      return img
    end,
  })
end

function Pandoc(doc)
  local blocks = doc.blocks
  local out = pandoc.List()
  local i = 1

  -- Optional eyebrow above the title, then title and metadata line.
  if is_eyebrow(blocks[1]) and blocks[2] and blocks[2].t == "Header" and blocks[2].level == 1 then
    out:insert(styled({ pandoc.Para(blocks[1].content[1].content) }, "Eyebrow"))
    i = 2
  end
  if blocks[i] and blocks[i].t == "Header" and blocks[i].level == 1 then
    -- The title is rendered in the body, not by pandoc's template, so an eyebrow can precede it.
    doc.meta.title = nil
    out:insert(styled({ pandoc.Para(blocks[i].content) }, "Title"))
    i = i + 1
    if blocks[i] and blocks[i].t == "Para" then
      out:insert(styled({ blocks[i] }, "Metadata"))
      i = i + 1
    end
  end

  while i <= #blocks do
    local b = blocks[i]
    local inl = inline_figure(b)
    if inl then
      out:insert(full_width(inl))
    elseif b.t == "Header" then
      b.level = math.max(b.level - 1, 1)
      out:insert(b)
    elseif b.t == "Table" then
      local w = widths_for(b)
      for c = 1, #b.colspecs do b.colspecs[c] = { b.colspecs[c][1], w[c] } end
      out:insert(b)
    elseif is_eyebrow(b) then
      out:insert(styled({ pandoc.Para(b.content[1].content) }, "Eyebrow"))
    elseif b.t == "Figure" then
      local cap = caption_from(blocks[i + 1])
      local fig = full_width(b)
      if cap then
        fig.caption = { long = { pandoc.Plain(cap) } }
        i = i + 1
      end
      out:insert(fig)
    elseif b.t == "Para" and #b.content == 1 and b.content[1].t == "Strong" then
      out:insert(styled({ pandoc.Para(b.content[1].content) }, "Label"))
    else
      out:insert(b)
    end
    i = i + 1
  end

  doc.blocks = out
  return doc
end
