# EV charger siting in Nablus

Nablus, Palestine has four public electric-vehicle chargers. This project finds the best places for new ones, using real Palestinian data, a spatial multi-criteria analysis (MCDA), and an AI assistant that runs entirely on your own computer and answers in Arabic or English.

![The map with the suggested sites](docs/images/app_map_en.png)

**What you can do with it**

- See a suitability score for every 100 m square of Nablus and 14 nearby communities, and the ten best sites.
- Change the weight of each criterion and watch the result update.
- Ask the assistant about sites ("best sites near An-Najah University") or about the licensing rules ("how long is a charging station licence valid?"). Legal answers cite the article and page. If the documents do not cover a question, it says so.

How the analysis works, its results and its limits: [docs/METHODOLOGY.md](docs/METHODOLOGY.md).

## Install and run (Windows)

You need:

1. [Python 3.12](https://www.python.org/downloads/)
2. [Ollama](https://ollama.com/download), for the assistant. Without it the map and tables still work.

Then:

1. Download or clone this repository, into a folder whose path has no Arabic letters.
2. Double-click **`install.bat`**. It sets everything up inside the project folder and downloads two language models (about 4.5 GB), so the first run takes a while.
3. Double-click **`run.bat`**. The app opens in your browser.

After installation the app works without internet, except for the map background.

<details>
<summary>The same steps by hand, in PowerShell</summary>

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python src\nablus_ev\prep.py      # clean the data
.venv\Scripts\python src\nablus_ev\mcda.py      # run the analysis
ollama pull qwen3.5:4b
ollama pull bge-m3
.venv\Scripts\python scripts\build_index.py     # index the regulations
.venv\Scripts\streamlit run app.py
```

</details>

## Using the app

The **AR / EN** button at the top switches the language and the direction of the page.

| Page | What is there |
| --- | --- |
| Map | Suitability score, suggested sites and existing chargers, over a satellite image. Click a site in the list to zoom to it. |
| Assistant | Questions about sites and regulations. It uses the weights and layers in the sidebar, and can change them ("set the population weight to 50%", "hide the roads"): the sliders and the map follow. An answer takes 10 to 35 seconds on a 4 GB graphics card. |
| Tables | Suggested sites (with CSV download), the score of each criterion, population, and how stable the result is. |
| Sources | Data sources, the regulations as PDF files, and the reason for each weight. |

![The assistant explaining how to set up a public charger](docs/images/app_assistant.png)

## Configuration

All settings are in one file, [config.yaml](config.yaml). Edit it in any text editor, save, and restart the app.

| Section | What it sets | Examples |
| --- | --- | --- |
| `weights` | Default weight of each criterion, with the reason and the values in published studies | `road_access` → `value: 0.25` |
| `landuse_scores` | Score of each kind of land, from 0 to 1 | `commercial: 1.0` |
| `mcda` | Cell size, distances and limits of the analysis | `road_max_m: 500`, `hazard_zone_m: 6`, `min_spacing_m: 500`, `top_n: 10` |
| `study_area` | Communities in the study, and how far outside the plans roads and places still count | `context_buffer_m: 2000` |
| `crs` | Coordinate systems (EPSG codes) | `metric: 32636` |
| `places`, `place_groups` | Other names people use for well-known places | `النجاح` for An-Najah University |
| `assistant` | What "near" means, and how many sites an answer lists | `near_m: 1000`, `default_sites: 5` |
| `rag` | Search in the regulations: model, minimum similarity, documents | `embedding_model: bge-m3`, `min_score: 0.50` |
| `llm` | Chat model and its limits | `default_model: qwen3.5:4b`, `temperature: 0` |
| `app` | Interface: language, layers shown at the start, transparency, map zoom and background | `language: ar`, `transparency: 45` |
| `paths` | Where each file is, from the project folder | `geopackage: data/processed/nablus.gpkg` |
| `downloads` | Where the raw data comes from (only for `scripts/fetch_*.py`) | `box: [35.15, 32.15, 35.35, 32.30]` |

Some changes need one more step:

| After changing | Run |
| --- | --- |
| `study_area`, `crs` | `.venv\Scripts\python src\nablus_ev\prep.py`, then `mcda.py` |
| `weights`, `landuse_scores`, `mcda` | `.venv\Scripts\python src\nablus_ev\mcda.py` |
| `rag.embedding_model`, `rag.chunk_chars`, `rag.documents` | `.venv\Scripts\python scripts\build_index.py` |
| `llm.default_model` | `ollama pull <model>` |

The sliders in the app, and the assistant, change the weights only until the page is closed; `config.yaml` sets where they start. If you change the analysis settings, some tests will fail, because they check the published result. Also run [qgis/validate_in_qgis.py](qgis/validate_in_qgis.py) again, so that the comparison uses the new settings.

## How it works

```mermaid
flowchart LR
    A[GeoMOLG, OSM, PCBS] --> B[prep.py] --> C[(nablus.gpkg)] --> D[mcda.py]
    P[Regulation PDFs] --> R[rag.py]
    D --> M[FastMCP server]
    R --> M
    M <--> G[Assistant: Ollama model]
    D --> U[Streamlit app]
    G --> U
    C --> Q[QGIS check]
```

| Part | File |
| --- | --- |
| Data preparation | [src/nablus_ev/prep.py](src/nablus_ev/prep.py) |
| Suitability analysis | [src/nablus_ev/mcda.py](src/nablus_ev/mcda.py) |
| Search in the regulations (RAG) | [src/nablus_ev/rag.py](src/nablus_ev/rag.py) |
| MCP server, ten tools | [src/nablus_ev/mcp_server.py](src/nablus_ev/mcp_server.py) |
| Assistant | [src/nablus_ev/agent.py](src/nablus_ev/agent.py) |
| Settings | [config.yaml](config.yaml), see [Configuration](#configuration) |
| Interface | [app.py](app.py), texts in [assets/translations.yaml](assets/translations.yaml) |
| QGIS check | [qgis/validate_in_qgis.py](qgis/validate_in_qgis.py) |

## Tests

```powershell
.venv\Scripts\python -m pytest -m "not llm"   # about a minute
.venv\Scripts\python -m pytest                # everything, about 10 minutes
```

They cover the data, the rules of the analysis, the comparison with QGIS, the regulations search, the MCP tools, the interface in both languages, and the assistant's answers. Tests that need Ollama are skipped when it is not running.

The same language model can word an answer differently from one run to the next, so an assistant test may occasionally fail.

## Data sources

| Data | Source | Licence |
| --- | --- | --- |
| Master plans, land use, community boundaries, substation | [GeoMOLG](https://geomolg.ps), Ministry of Local Government | None published; used here for non-commercial university work |
| Roads and points of interest | [OpenStreetMap](https://www.openstreetmap.org/copyright), through the [HOT exports on HDX](https://data.humdata.org/organization/hot) | ODbL |
| Population, 2017 census | [Palestinian Central Bureau of Statistics](https://www.pcbs.gov.ps/Downloads/book2364.pdf), Table 25 | Not stated |
| Existing chargers | Checked by hand on Google Maps | – |
| Regulations | See [data/raw/docs/SOURCES.md](data/raw/docs/SOURCES.md) | Official documents |
| Map background | Esri World Imagery, Light Gray Canvas and World Transportation | Esri terms of use |

The map library, [Leaflet](https://leafletjs.com), is included in [assets/leaflet](assets/leaflet) under its own BSD licence.
