# CLAUDE.md — Nablus EV charger siting (GIS + AI course project)

## How to work with this user (read first)

- **Reply in Palestinian Arabic** (العامية الفلسطينية), short and clear. Code, file names and commands stay in English.
- The user is **new to GIS and spatial analysis**. Before each step, explain in 2–4 simple sentences what you are about to do and why, then **wait for "يلا" / "تمام" / approval** before writing files or running long commands. One step at a time; never build several steps in one go.
- After each step: say what changed, how to check it (a command to run, or what to look at in QGIS / the browser), and what the next step is.
- The user runs **Windows + PowerShell** inside VS Code. Give PowerShell commands (not bash). Keep everything inside the project venv (the user has another big project on this PC; do not install anything globally).
- After each finished step, commit and push to GitHub (`origin main`). Commit message: English, short, describes the work only, no "Step"/number, no trailers (e.g. `setup environment`).
- Deadline: about 2 days from 2026-12-10. Prefer simple, working solutions over clever ones.

## Project goal

Find the most suitable sites for new **electric-vehicle (EV) chargers in Nablus, Palestine** (only 4 public chargers exist today), using real Palestinian data, a spatial multi-criteria analysis (MCDA), and an AI assistant that answers questions in Arabic about the results and about the planning regulations.

Course requirements (all must be met):
1. Real data: **GeoMOLG** (land use / master plans), **OSM** (roads, parking, fuel, malls, …), **PCBS** (population by locality), planning documents for RAG.
2. **QGIS** for data preparation checks and for **validating** the Python results.
3. Spatial analysis in **Python (GeoPandas)**: grid + weighted overlay (MCDA), buffers, distances, spatial joins.
4. A **FastMCP server** exposing the analysis as tools.
5. A **local LLM via Ollama** (model selectable), using the MCP tools (tool calling).
6. **RAG** over the planning documents, with **citations**, and an explicit **"ما في معلومات كافية"** answer when the documents do not cover the question.
7. **Streamlit UI**: chat + interactive map (folium) + layer toggles + tables + sources panel + model selector.
8. **Acceptance tests**, including a comparison against QGIS.
9. Simple install **without Docker** (Windows).

## Study area (decided with the user)

Nablus city master plan **plus 14 adjacent communities** that each have an approved master plan on GeoMOLG (within 1 km of the city plan):
صرة، بيت وزن، زواتا، اجنسنيا، بيت ايبا، عصيرة الشمالية، عزموط، سالم، دير الحطب، روجيب، بيت فوريك، عراق بورين، بورين، تل
(GeoMOLG also uses the combined names "صرة وبيت وزن" and "اجنسنيا و زواتا" for a few polygons — keep them.)
Area ≈ 62.8 km² → about 6,300 cells at 100 m. The MCDA runs only inside the master-plan polygons (that is where we have land-use data).

## Data already downloaded (in `data/raw/`, do not re-download unless needed)

| path | content | source / licence |
| --- | --- | --- |
| `data/raw/geomolg/master_plans.esrijson` | 5,619 approved master-plan land-use polygons for the study communities. Fields: `LandUse_Arabic`, `CommunityName_Arabic`, `ApprovalYear`, … CRS **EPSG:28191**. Nablus plan = 3,002 polygons, approved 2013. | GeoMOLG, service 268 layer 1 |
| `data/raw/geomolg/landuse_classes.csv` | the 64 distinct `LandUse_Arabic` values with polygon count, area, and a **suggested** category (commercial / public / residential / industrial / parks / road / excluded / review). Review it with the user before using it. | derived |
| `data/raw/geomolg/communities.esrijson` | 64 community land boundaries around Nablus, with Arabic/English names, `Ref_C_MOLG`, and % of land in Areas A/B/C (`PercentageofAreaA`, `PercentageofAreeB` [sic], `PercentageofAreaC`). | GeoMOLG, service 146 layer 0 |
| `data/raw/geomolg/substations.esrijson` | 1 Palestinian 161/33 kV substation in the area (X 167628, Y 180183, EPSG:28191). | GeoMOLG, service 151 layer 0 |
| `data/raw/osm/roads_nablus.parquet` | 5,606 OSM road lines (column `highway`), clipped to lon 35.15–35.35, lat 32.15–32.30. Geometry column is named **`geom`**. | HOT OSM export on HDX, ODbL, updated 2026-12-03 |
| `data/raw/osm/poi_nablus.parquet` | 2,477 OSM points of interest (`amenity`, `shop`, `name`, `name_ar`, …). Mostly points, some polygons. | HOT OSM export on HDX, ODbL |
| `data/raw/existing_chargers.csv` | the 4 existing chargers (WGS84), verified by the user from Google Maps. | user |
| `data/raw/hdx/pse_admin2.geojson` | governorate boundaries (only adm2 exists on HDX; no locality polygons). | OCHA COD-AB, CC BY-IGO |
| `data/raw/docs/*.pdf` + `SOURCES.md` | planning documents for RAG (see below). | see SOURCES.md |

**Still missing (user must download manually in the browser):** PCBS census 2017 preliminary results, `https://www.pcbs.gov.ps/Downloads/book2364.pdf`. Table 25 ("السكان في فلسطين حسب التجمع، 2017") has population per locality (e.g. Nablus 156,906; Nablus governorate 388,321). No locality codes → build `data/raw/pcbs_population_2017.csv` (columns: `name_ar`, `name_en`, `population_2017`) by hand for the 15 study communities and join by normalised Arabic name.

### Existing chargers

| id | name | lat | lon | note |
| --- | --- | --- | --- | --- |
| 1 | بجانب كازية كنعان | 32.21856 | 35.26925 | 15 m from "محطة كنعان للمحروقات" (OSM); land use مركز تجاري رئيسي |
| 2 | موقف شارع المطحنة (قرب شارع الملك فيصل) | 32.22411 | 35.25906 | inside a parking lot not mapped in OSM |
| 3 | موقف مقابل KFC – شارع رفيديا | 32.22653 | 35.22511 | land use مواقف عامة |
| 4 | شواحن معرض BYD | 32.22103 | 35.19019 | outside the Nablus plan, inside the Sarra plan (2016) |

## Feasibility findings (tested 2026-12-10) — avoid these traps

### GeoMOLG (geomolg.ps)
- No download button, but the public Geocortex viewer proxies ArcGIS REST:
  `https://geomolg.ps/Geocortex/Essentials/REST/sites/A3/map/mapservices/<service_id>/rest/services/x/MapServer/<layer_id>/query`
  (layer list: same URL without `/<layer_id>/query`, with `?f=json`; site config: `.../REST/sites/A3/map?f=json`).
- Useful services: 268 approved master plans (layer 1 = land use, layer 2 guide roads, table 5 regulations); 146 community land boundaries; 284 governorates; 151 electricity (layer 0 = substations, layer 3 = 161 kV lines); 26 roads; 24 buildings; 32 built-up areas; 155 transport master plan.
- Only `f=json` works (`f=geojson` is refused). Max 2,000 records per request → paginate with `resultOffset` + `orderByFields=OBJECTID` + a `where`.
- **Firewall (WAF) traps**: `where=1=1` and dotted field names like `Communities_LandBoundaries.GovernorateName_English` return an HTML page "The URL you requested has been blocked" (Attack ID 20000050) and can **ban the IP for ~20 minutes**. Use `where=OBJECTID>0`, plain field names, or an envelope (`geometry` + `geometryType=esriGeometryEnvelope`). Send requests one at a time with a short sleep.
- On joined layers (service 146) sending `resultOffset` returns **0 rows** → use a plain envelope query there.
- `geopandas.read_file("x.esrijson")` reads the saved JSON directly (GDAL ESRIJSON driver). Run `.make_valid()`: a few polygons are invalid.
- Several plan versions can overlap (amendments); where they overlap keep the latest `ApprovalYear`.
- Arabic names differ between layers (e.g. `اجنسنيا` vs `اجنيسينيا`, `بيت وزن ` with trailing space, `حوارة` vs `حواره`) → always strip and normalise before matching.
- Licence: no explicit open licence published. For a non-commercial university project, cite GeoMOLG (Ministry of Local Government) in the README and report.
- Script: `scripts/fetch_geomolg.py` (already respects all of the above).

### OpenStreetMap
- The Overpass API and Geofabrik reset connections from our test machine. **HOT exports on HDX** (`hotosm_pse_roads`, `hotosm_pse_points_of_interest`, `hotosm_pse_buildings`) work and are updated weekly. Script: `scripts/fetch_osm.py`. Overpass may work on the user's PC; it is optional.
- OSM coverage in Nablus is incomplete: 0 chargers, 12 fuel stations, only 8 parking features, 3 malls, 181 supermarkets, 3 universities, 12 hospitals, ~3,900 buildings in the city. → Do **not** use OSM buildings or OSM parking alone for density; use master-plan land use + PCBS population instead, and say so in the report.
- Main roads in the city: 23 primary, 82 secondary, 65 tertiary segments; their midpoints fall inside the master-plan "شارع مصدق" polygons (good alignment between OSM and GeoMOLG after reprojection).

### PCBS
- `pcbs.gov.ps` sends an incomplete SSL certificate chain: browsers work, but Python `requests`/curl fail with `CERTIFICATE_VERIFY_FAILED`. Download files manually; never disable SSL verification.
- HDX population (`cod-ps-pse`) is only at West Bank / Gaza level — not useful for localities.

### CRS
- GeoMOLG data: **EPSG:28191** (Palestine 1923 / Palestine Grid). pyproj 3.8 / PROJ 9.8 transforms 28191 → 4326 with a Helmert transformation (~2 m accuracy). Make sure pyproj does not fall back to the "Ballpark" transformation (hundreds of metres off).
- Do all analysis in **EPSG:32636** (UTM 36N, metres). Use EPSG:4326 only for folium display.

### Planning documents (RAG)
- `ev_charging_stations_regulation_7_2022.pdf` — **نظام محطات شحن المركبات الكهربائية رقم 7 لسنة 2022**. Key fact: "منطقة الخطورة: منطقة نصف قطرها ستة أمتار كحد أدنى تحيط بمحطة الشحن" (hazard zone ≥ 6 m radius). Permits from سلطة الطاقة after a recommendation from مجلس تنظيم قطاع الكهرباء; written approval from the distribution company; smart meter.
- Also: buildings outside master plans regulation 1/2016; local authorities law 1/1997. Optional: building & planning regulation 6/2011 article-by-article HTML on maqam.najah.edu/legislation/541/ (clean text, easy to cite).
- All PDFs are **real text (not scanned)**, ~1,700 chars/page, extract with PyMuPDF. But extraction swaps lam-alef ligatures ("األساسي" for "الأساسي", "خالف" for "خلاف") and scrambles some digits.
  → Normalise **both** the indexed text and the query the same way: remove tashkeel/tatweel, `أ/إ/آ → ا`, `لا → ال`, `ى → ي`, `ة → ه`. Keep the original text for display in citations.
- Chunk by article: split on the pattern `)n( مادة` (how "مادة (n)" comes out of the PDF). Store doc title, page, article number per chunk.
- Test result with `bge-m3` embeddings (78 chunks): relevant questions scored 0.61–0.66 cosine and found the right article (Arabic and English questions); an out-of-scope question (charging prices) scored 0.43. → Threshold ≈ **0.50**: below it answer "ما في معلومات كافية بالوثائق".
- Pass the **user's original question** to retrieval; small models sometimes rewrite it into a vague English query.

### LLM (Ollama) — tested tool calling with 4 Arabic/English prompts
| model | correct | notes |
| --- | --- | --- |
| `qwen3.5:4b` | 4/4 | **default**. 3.3 GB → partly offloaded to CPU on the 4 GB GTX 1650 Super; check with `ollama ps` |
| `qwen2.5:3b` | 3/4 | **fallback**, faster (1.9 GB); tends to translate search queries to English |
| `qwen3.5:2b` | 3/4 | ok |
| `llama3.2:3b` | 2/4 | sent `"5"` as a string; once printed JSON instead of a tool call |
| `qwen3:4b` | 0/4 | kept "thinking", never called a tool — do not use |

- `qwen3.5` thinks by default (long self-debate). **Always pass `think=False`** to `ollama.chat(...)`. In a terminal: `ollama run qwen3.5:4b --think=false` or `/set nothink`.
- Always set `options={"temperature": 0, "num_ctx": 4096, "num_predict": 700}` — one model looped for 4,000+ tokens without a limit.
- Validate/coerce tool arguments in Python (e.g. `int(n)`).
- Embeddings: `bge-m3` via `ollama.embed`. 78 chunks took 66 s on CPU; compute once and save (`.npz`/`.npy`), no vector DB needed.
- The Windows console shows Arabic letters reversed — display issue only; Streamlit renders fine.

### Integration (verified end-to-end on Linux)
- `fastmcp` 4.2.8 stdio server + `fastmcp.Client("mcp_server.py")`; convert `tool.inputSchema` directly into Ollama's `tools=[{"type":"function","function":{name, description, parameters}}]`.
- Inside Streamlit, call async MCP code with `asyncio.run(...)` per request — worked without event-loop errors (checked with `streamlit.testing.v1.AppTest`). Each call starts a new MCP session (fine for this project). Many online tutorials target fastmcp 2.x; check the installed version's API.
- `st_folium(m, height=..., returned_objects=[])` to avoid reruns on every map move.
- The 100 m MCDA on ~3,200 cells (city only) ran in under 1 s.

## User machine (Windows)
- GTX 1650 Super (4 GB VRAM), i5-9400F, 16 GB RAM.
- Python 3.12.10 installed via the Python install manager: **`py -3.12` works, bare `python` does not** (it opens the Microsoft Store). Create the venv with `py -3.12 -m venv .venv`, then use `.venv\Scripts\python` / `.venv\Scripts\Activate.ps1`.
- If activation is blocked: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
- Ollama installed; `qwen3.5:4b`, `qwen2.5:3b`, `bge-m3` already pulled.
- QGIS: install the LTR version if not already installed.
- Avoid project paths with Arabic characters or inside OneDrive.

## Recommended stack (versions that worked together)
`geopandas==1.2.1 shapely==2.2.0 pyproj==3.8.0 pyogrio==0.13.0 pyarrow pandas numpy folium==1.0.0 streamlit==1.68.0 streamlit-folium==0.28.1 fastmcp==4.2.8 ollama==0.6.5 pymupdf==2.2 pyyaml pytest requests`
geopandas 1.x uses pyogrio wheels with GDAL bundled → no fiona, no OSGeo4W, no conda needed. Pin versions in `requirements.txt`; if a pinned version has no wheel for Python 3.12 on Windows, relax that one pin.

## Suggested repo layout
```
CLAUDE.md  README.md  requirements.txt  config.yaml  .gitignore
install.bat  run.bat                 # use py -3.12, create .venv, pip install, streamlit run app.py
app.py                               # Streamlit UI
src/nablus_ev/
  config.py      # paths, CRS, study communities, load config.yaml
  prep.py        # raw -> data/processed/nablus.gpkg (EPSG:32636 layers)
  mcda.py        # grid, criteria, normalisation, weights, exclusions, top sites
  rag.py         # PDF -> chunks -> bge-m3 embeddings, search with threshold + citations
  mcp_server.py  # FastMCP tools
  agent.py       # Ollama tool-calling loop over MCP tools (think=False)
scripts/         # fetch_geomolg.py, fetch_osm.py, build_index.py, reference/ (feasibility test scripts)
qgis/            # validate_in_qgis.py (run in the QGIS Python console) + instructions
tests/           # pytest acceptance tests
docs/            # methodology, data sources, results, screenshots
data/raw/  data/processed/
```
`scripts/reference/` holds the working feasibility scripts (MCDA prototype, tool-calling test, RAG test, MCP server/bridge, Streamlit smoke app). Reuse their patterns; paths inside them point to the old test machine and must be adapted.

## MCDA design (proposed — confirm with the user)
Criteria (each normalised 0–1, higher = better), weights in `config.yaml`, editable from the UI sidebar:
| criterion | data | rule | weight |
| --- | --- | --- | --- |
| road access | OSM primary/secondary/tertiary | 1 − dist/500 m | 0.25 |
| attractors | OSM mall, supermarket, university, hospital, parking, bus_station, marketplace | count within 500 m, scaled | 0.20 |
| land use | master plan via `landuse_classes.csv` | commercial 1.0, public 0.8, industrial 0.7, residential 0.5, parks/road 0.3 | 0.20 |
| population | PCBS 2017 / community area | density scaled | 0.15 |
| coverage gap | existing chargers | dist/2000 m (capped at 1) | 0.10 |
| grid power | GeoMOLG substation | 1 − dist/3000 m | 0.10 |

Exclusions (score = 0): land use category `excluded` (cemeteries, archaeological sites, wadis, agricultural/green, wells/springs), outside the master plans, within the 6 m hazard zone of fuel stations (regulation 7/2022). Top sites: greedy pick of the highest cells with ≥ 500 m spacing. Do a sensitivity check (e.g. equal weights) for the report.

## MCP tools (proposed)
`top_sites(n, min_spacing_m)`, `score_location(lat, lon)` (criteria breakdown + land use + community), `count_features(kind, community?)`, `nearest(kind, lat, lon)`, `list_existing_chargers()`, `run_mcda(weights)`, `search_regulations(question)` (passages + doc/page/article + `enough_info` flag), `study_area_info()`.

## Step plan (do one step at a time, explain → approve → do → verify → commit)
1. **Setup**: venv with `py -3.12`, `requirements.txt`, `.gitignore` (ignore `.venv/`, `__pycache__/`, large intermediates), verify `import geopandas, streamlit, fastmcp, ollama`.
2. **Data prep** (`prep.py`): read raw files, reproject to 32636, make_valid, keep latest plan versions, join land-use categories, build `data/processed/nablus.gpkg`. Open it in **QGIS** with the user to look at the layers.
3. **PCBS population**: user downloads book2364.pdf; build the CSV for the 15 communities; join.
4. **MCDA** (`mcda.py`): 100 m grid, criteria, weights, exclusions, top sites; save layers to the gpkg; show a quick map.
5. **QGIS validation**: `qgis/validate_in_qgis.py` recomputes distance-to-road and the exclusion mask with QGIS algorithms (e.g. `native:joinbynearest`, `native:buffer`) on the same grid and exports CSV; `tests/test_qgis_compare.py` checks differences < 1 m / identical exclusions.
6. **RAG** (`rag.py`, `scripts/build_index.py`): chunk by article, normalise, embed with bge-m3, save; search with threshold + citations.
7. **MCP server** (`mcp_server.py`) + **agent loop** (`agent.py`, `think=False`, max 4 tool rounds).
8. **Streamlit** (`app.py`): sidebar (model selector from `ollama.list()`, weights sliders, layer toggles), tabs: Map / Chat / Tables / Sources.
9. **Tests** (`pytest`): data integrity (CRS, counts), MCDA rules (exclusions → 0, weights sum to 1, spacing), RAG (EV regulation question finds article with the 6 m hazard zone; price question → not enough info), MCP tools via in-memory client, QGIS comparison. Skip LLM tests automatically if Ollama is not running.
10. **Docs**: README in Arabic (install/run on Windows, data sources + licences, screenshots), methodology and results for the report.
