# Authorities Places Pipeline

*(English version first, Chinese version 中文版 follows below)*

A three-step pipeline that produces `authorities_places.xml`:

```
Step 1 (extract place names) -> Step 2 (dedupe + build XML) -> Step 3 (optional: add coordinates/Wikipedia links)
   Route A or Route B              same step for both routes         standalone script, rerun anytime
```

- **Step 1** has two routes, depending on whether your Gemini API quota is available:
  - **Route A**: call the Gemini API locally from code (`gemini_place_extractor.py`)
  - **Route B**: manually paste the files into the Gemini web app -- no code needed
- **Step 2** is identical regardless of which route you used: it dedupes the
  `places_raw.csv` from step 1 and builds `authorities_places.xml`.
- **Step 3** is a standalone script, `enrich_places_geo.py`, that looks up
  coordinates and a Wikipedia link for each place in `authorities_places.xml`.
  It's fully decoupled from steps 1-2 and can be rerun on its own at any time
  (e.g. after you manually fix a few place names).

---

## Step 1 · Route A: call the Gemini API locally

```bash
pip install google-genai
export GEMINI_API_KEY="your-key-here"   # or GOOGLE_API_KEY

python gemini_place_extractor.py --phase extract --data-dir ./data --out-dir ./output
```

- The script scans every XML file under `data/` and keeps only the ones
  whose root element is TEI (`{http://www.tei-c.org/ns/1.0}TEI`) or a
  catalog `c:object` record (`{http://exist-db.org/ns/catalog}object`).
- It calls Gemini **once per file, one file at a time** (never batching
  multiple files into one request -- that's what causes missed entries), and
  strips out `c:character-dimensions` (bulky per-character rubbing/engraving
  measurements with zero place-name content) before sending the file, to
  save tokens and keep the signal clean.
- Output: `output/places_raw.csv` (one row per place per source file, not deduplicated).
- Default model is `gemini-3.5-flash` (fast, cheap). If you notice missed
  place names or weak pinyin quality, add `--model gemini-3.1-pro` for a
  stronger (slower, pricier) model.

**If your API quota runs out, skip this and use Route B instead.**

---

## Step 1 · Route B: paste files into the Gemini web app (no code)

1. Open [gemini.google.com](https://gemini.google.com) or
   [aistudio.google.com](https://aistudio.google.com).
2. **Upload one XML file at a time** (same reasoning as Route A -- batching
   multiple files in one go makes the model miss entries).
3. After each upload, send this prompt (copy as-is, swap in the real filename for `{filename}`):

   ```
   You are helping me build a gazetteer from a scholarly TEI/XML corpus about
   historical sites in China.

   Read the XML file I uploaded (filename: {filename}) and list every distinct
   place name it mentions: mountains, villages, towns, counties, provinces,
   districts, cities, rivers, lakes, monasteries, caves, cliffs, gates, peaks,
   ridges, valleys, pools, reservoirs, parks, institutions, generic sites,
   countries, continents, and similar geographic or institutional place names.

   For each place give:
   - name_zh: the Chinese form exactly as written in the document
   - pinyin: Hanyu Pinyin romanization (syllables separated by spaces, no hyphens)
   - english_gloss: a short idiomatic English translation if one is natural, otherwise leave empty
   - type: the best short category label
   - source_file: {filename}

   List each distinct place only once, even if mentioned many times. Ignore
   person names, book titles, and dates. If you're not confident something is
   actually a place, leave it out rather than guessing.

   Format the result as a CSV table with exactly these column headers:
   name_zh,pinyin,english_gloss,type,source_file
   ```

4. Copy the CSV the model returns. **Append the results from every file into
   one local file, `output/places_raw.csv`** (keep the header row
   `name_zh,pinyin,english_gloss,type,source_file` only once at the top;
   paste only the data rows for every file after the first).
5. Once `places_raw.csv` covers all your files, move on to Step 2 -- same as Route A from here.

> The web app doesn't force strict JSON/CSV formatting, so occasionally the
> CSV may come out slightly malformed (e.g. a stray comma inside a field).
> Worth opening `places_raw.csv` in Excel/Numbers once to confirm the column
> count lines up before moving on.

---

## Step 2 · Dedupe + build authorities_places.xml (shared by both routes)

Whether `output/places_raw.csv` came from Route A or was hand-assembled via
Route B, this command is identical (purely local, no API calls):

```bash
python gemini_place_extractor.py --phase build-xml --out-dir ./output
```

Output:

| File | Contents |
|---|---|
| `output/authorities_places_deduped.csv` | one row per unique place -- **worth a manual proofreading pass** |
| `output/authorities_places.xml` | the final XML (no coordinates/Wikipedia links yet at this point) |

Dedupe logic: places are merged by `(name_zh, normalized pinyin)` across all
source files; `mentioned_in_TEI` lists every source filename, comma-joined.
IDs are derived from pinyin (spaces -> underscores; falls back to the
English gloss if there's no pinyin); if two places would get the same ID, a
`_2`, `_3`, ... suffix is added automatically.

---

## Step 3 (optional) · Add coordinates and Wikipedia links

```bash
pip install requests

python enrich_places_geo.py \
  --in  output/authorities_places.xml \
  --out output/authorities_places.xml
```

(Passing the same path to `--in` and `--out` updates the file in place --
the whole tree is read into memory first, so this is safe.)

For each `<place>`:

1. Look up coordinates via OSM Nominatim (a free geocoder) -- tries the
   pinyin form first, falls back to the Chinese name if that finds nothing.
   On a hit, writes `<coordinates><lat>/<lon></coordinates>` and
   `<geo_source>OSM</geo_source>`.
2. Search Chinese Wikipedia for `name_zh` to fill `<Wikipedia_link>`; if
   nothing turns up there, retries against English Wikipedia using the
   pinyin form.
3. Places that already have coordinates/a Wikipedia link are **skipped by
   default**; pass `--redo-existing` to force re-querying everything.
4. Places where nothing is found get `<geo_source>None</geo_source>`
   (matching the `Shieryan_Zhai` entry in your original sample XML) rather
   than a fabricated coordinate.

**One thing you must do before running this for real**: open
`enrich_places_geo.py` and replace the placeholder email in `USER_AGENT`
at the top with your real contact info (email or project URL). This is
required by OSM Nominatim's usage policy -- anonymous/placeholder
User-Agents can get rate-limited or blocked.

**On accuracy**: both Nominatim and Wikipedia search are free-text matching,
so obscure historical place names (a small hermitage, a cliff carving, a
Republican-era village) will often return nothing, and occasionally an
unrelated place with the same name gets matched instead. Treat this
script's output as a first pass worth spot-checking, not a final authority.

This script is fully independent of steps 1-2 -- it doesn't need Gemini or
the original `data/` XML files, and can be rerun on `authorities_places.xml`
on its own at any time.

---

## File list

| File | Purpose |
|---|---|
| `gemini_place_extractor.py` | Step 1 (Route A) + Step 2 |
| `enrich_places_geo.py` | Step 3 (optional) |
| `README.md` | this file |

---
---

# 地名权威库（Authorities Places）构建流程

*(英文版在上面，这是中文版)*

三步流程，产出 `authorities_places.xml`：

```
第一步（提取地名）→ 第二步（去重 + 生成 XML）→ 第三步（可选：补坐标/维基链接）
   方案 A 或 方案 B         两种方案共用同一步骤          单独的 py，随时可重跑
```

- **第一步**有两种方案，看你的 Gemini API 额度够不够：
  - **方案 A**：本地代码调用 Gemini API（`gemini_place_extractor.py`）
  - **方案 B**：手动把文件传到网页版 Gemini，不用写代码
- **第二步**不管你用方案 A 还是方案 B，做的事完全一样：把第一步产出的
  `places_raw.csv` 去重、生成 `authorities_places.xml`。
- **第三步**是独立脚本 `enrich_places_geo.py`，给 `authorities_places.xml` 里
  每个地名查经纬度坐标和维基百科链接。跟前两步完全解耦，可以随时单独重跑
  （比如你手动改了几个地名之后，只想重新查一下坐标）。

---

## 第一步 · 方案 A：本地调用 Gemini API

```bash
pip install google-genai
export GEMINI_API_KEY="你的key"   # 也可以用 GOOGLE_API_KEY

python gemini_place_extractor.py --phase extract --data-dir ./data --out-dir ./output
```

- 脚本会扫描 `data/` 下所有 XML，只挑出根标签是 TEI
  （`{http://www.tei-c.org/ns/1.0}TEI`）或 `c:object`
  （`{http://exist-db.org/ns/catalog}object`）的文件。
- **逐个文件**单独调用一次 Gemini（不合并多文件请求，避免遗漏），并且会先把
  `c:character-dimensions`（逐字符的拓片测量数据，跟地名无关但体积巨大）删掉
  再发给模型，省 token 也让信号更干净。
- 输出：`output/places_raw.csv`（每个文件、每个地名一行，未去重）。
- 默认模型 `gemini-3.5-flash`（快、便宜）；如果发现地名遗漏或拼音质量不够，
  加 `--model gemini-3.1-pro` 换成推理能力更强的模型。

**如果 API 额度用完了，跳过这一步，改用方案 B。**

---

## 第一步 · 方案 B：手动传给网页版 Gemini（不需要代码）

1. 打开 [gemini.google.com](https://gemini.google.com) 或
   [aistudio.google.com](https://aistudio.google.com)。
2. **一次只上传一个 XML 文件**（跟方案 A 一样——一次丢多个文件容易让模型漏地名）。
3. 每次上传后，发送下面这段提示词（可以直接复制，`{filename}` 换成实际文件名）：

   ```
   你在帮我建立一个地名词表，语料是关于中国历史遗址的 TEI/XML 学术文档。

   请通读我上传的 XML 文件（文件名：{filename}），列出文中出现的每一个不重复的
   地名：山、村、镇、县、省、市、区、河、湖、寺庙、洞窟、崖、门、峰、岭、谷、
   潭、水库、公园、机构、遗址、国家、大洲等地理或机构性质的地名。

   每个地名给出：
   - name_zh：文中出现的中文原文
   - pinyin：汉语拼音（音节间用空格分开，不要用连字符）
   - english_gloss：如果有自然的英文意译就给出，没有就留空
   - type：最合适的简短类型标签
   - source_file：{filename}

   同一个地名哪怕反复出现也只列一次。不要把人名、书名、纪年当作地名。
   拿不准是不是地名的话，宁可漏掉也不要瞎猜。

   请把结果整理成一个 CSV 表格，列名固定为：
   name_zh,pinyin,english_gloss,type,source_file
   ```

4. 把模型返回的 CSV 内容复制出来。**多个文件的结果，全部追加拼到同一个本地
   文件 `output/places_raw.csv` 里**（第一次记得保留表头行 `name_zh,pinyin,
   english_gloss,type,source_file`，之后每个文件的结果只贴数据行、不要重复
   表头）。
5. 全部文件处理完、`places_raw.csv` 攒齐之后，就可以进入第二步——跟方案 A
   之后的操作完全一样。

> 网页版没有强制 JSON 输出格式，模型偶尔可能给出不太规范的 CSV（比如某个字段里
> 恰好带逗号）。粘贴进 `places_raw.csv` 之后建议用 Excel/Numbers 打开看一眼，
> 确认列数对得上、没有错位。

---

## 第二步 · 去重 + 生成 authorities_places.xml（两种方案共用）

不管 `output/places_raw.csv` 是方案 A 自动生成的，还是方案 B 手动攒出来的，
下面这条命令完全一样（这一步纯本地处理，不调用任何 API）：

```bash
python gemini_place_extractor.py --phase build-xml --out-dir ./output
```

输出：

| 文件 | 内容 |
|---|---|
| `output/authorities_places_deduped.csv` | 去重后每个地名一行，**建议先人工过一遍再放心用** |
| `output/authorities_places.xml` | 最终 XML（此时还没有坐标/维基链接） |

去重逻辑：按 `(name_zh, 规范化后的 pinyin)` 合并同一个地名在不同文件里的多次
出现，`mentioned_in_TEI` 把所有提到该地名的文件名用逗号拼起来。ID 用拼音生成
（空格换下划线；没拼音就退而用英文释义），重名自动加 `_2`、`_3` 后缀。

---

## 第三步（可选）· 补坐标和维基百科链接

```bash
pip install requests

python enrich_places_geo.py \
  --in  output/authorities_places.xml \
  --out output/authorities_places.xml
```

（`--in` 和 `--out` 填一样的路径就是原地更新；这个脚本会先把整棵 XML 树读进
内存再写回，所以是安全的。）

对每个 `<place>`：

1. 先用 OSM Nominatim（免费地理编码服务）查坐标——优先用拼音查，查不到再用
   中文名重试；查到就写入 `<coordinates><lat>/<lon></coordinates>` 和
   `<geo_source>OSM</geo_source>`。
2. 用中文维基百科搜索 `name_zh` 找 `<Wikipedia_link>`；中文维基没有的话，再用
   拼音查一次英文维基。
3. 如果一个地名已经有坐标/维基链接了，**默认会跳过**，不重复查询；想强制
   全部重新查一遍，加 `--redo-existing`。
4. 什么都查不到的地名，会写 `<geo_source>None</geo_source>`（跟你原来样例
   XML 里 `Shieryan_Zhai` 那条一致），不会硬造坐标。

**运行前必须做的一件事**：打开 `enrich_places_geo.py`，把顶部 `USER_AGENT`
里的 `replace-with-your-email@example.com` 换成你真实的联系方式（邮箱或项目
链接）。这是 OSM Nominatim 的使用政策要求——匿名/占位的 User-Agent 请求会被
限流甚至拒绝。

**关于准确度**：Nominatim 和维基百科搜索都是自由文本匹配，对于很小众的历史
地名（一座小庵堂、一处摩崖、一个民国时期的村子）经常查不到，偶尔也可能因为
重名而查到不相关的地方。这一步的输出建议当作初稿，人工抽查一遍比较稳妥，
不要直接当作最终权威数据使用。

这个脚本跟前两步完全独立，不需要 Gemini、也不需要 `data/` 原始 XML，随时可以
单独针对 `authorities_places.xml` 重新跑。

---

## 文件清单

| 文件 | 作用 |
|---|---|
| `gemini_place_extractor.py` | 第一步（方案 A）+ 第二步 |
| `enrich_places_geo.py` | 第三步（可选） |
| `README.md` | 本文件 |