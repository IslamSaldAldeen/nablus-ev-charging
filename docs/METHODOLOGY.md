# Methodology and results

## Summary

We scored 6,264 squares of 100 m in Nablus and 14 nearby communities by how well each would suit a public EV charger. The ten best sites are all in Nablus city. Seven of them are in the east, around Askar and Balata, each at least 1.9 km from the nearest charger today. The best one, in Askar, scores 0.88 out of 1.

The ranking holds up well: when any one weight is changed by 25%, at least nine of the ten sites stay. Recomputing the distances and the excluded areas in QGIS gave the same values.

The scores rank places against each other. Each site still needs a field visit and the approval of the electricity company.

## Study area and data

The study area is the Nablus master plan plus 14 communities with an approved master plan nearby: 62.8 km² and 248,142 people (2017 census, including four refugee camps).

| Data | Source | How it was prepared |
| --- | --- | --- |
| Land use | GeoMOLG master plans | Plans not yet approved were removed. Where plans overlap, the newest was kept. 64 land-use names were grouped into eight categories. |
| Roads, shops, services | OpenStreetMap | Clipped to the study area plus 2 km |
| Population | PCBS 2017 census, Table 25 | Spread evenly over the inhabited land of each community |
| Existing chargers | Google Maps, by hand | Four points |
| Power | GeoMOLG | One 161/33 kV substation |

All measurements use EPSG:32636 (UTM 36N, metres). GeoMOLG data comes in the Palestine Grid (EPSG:28191), and its conversion is accurate to about 2 m.

## Suitability analysis

Each square gets a value from 0 to 1 for six criteria. The score is their weighted sum.

| Criterion | Weight | How the value is calculated |
| --- | --- | --- |
| Road access | 25% | 1 on a main road, falling to 0 at 500 m |
| Points of interest | 20% | Shops, universities, hospitals, parking and bus stations within 500 m; ten or more give 1 |
| Land use | 20% | Commercial and parking 1.0, public 0.8, industrial 0.7, residential 0.5, parks and roads 0.3 |
| Population density | 15% | People per km² within 500 m; 8,000 or more give 1 |
| Distance from existing chargers | 10% | 0 at a charger, rising to 1 at 2 km |
| Near the power substation | 10% | 1 at the substation, falling to 0 at 3 km |

**Weights.** We compared two published studies: Islamabad (Wajid et al., 2026) and Istanbul (Guler & Yomralioglu, 2020). They differ from each other and neither covers Nablus, so the final weights are our own judgement. The reason for each is on the Sources page of the app.

**Excluded land.** 273 squares score 0 because they are cemeteries, archaeological sites, valleys, farmland or the Old City. The rule also excludes any square whose centre is within 6 m of a fuel station, from the hazard zone in regulation 7/2022. No square centre turned out to be that close.

**Choosing sites.** The highest square is taken first, then the next highest that is at least 500 m from every site already chosen.

## Results

| Rank | Nearest street | Land use | Score | Distance to nearest charger | Latitude, longitude |
| --- | --- | --- | --- | --- | --- |
| 1 | عسكر القديم (Old Askar, west) | Commercial | 0.88 | 2,194 m | 32.2175, 35.2925 |
| 2 | شارع بلاطة عسكر (Balata–Askar Street) | Commercial | 0.84 | 1,951 m | 32.2095, 35.2870 |
| 3 | شارع الحسبة (Al-Hisba Street) | Commercial | 0.81 | 1,950 m | 32.2140, 35.2892 |
| 4 | شارع القدس (Al-Quds Street) | Refugee camp | 0.80 | 1,954 m | 32.2059, 35.2837 |
| 5 | شارع رفيديا (Rafidia Street) | State land | 0.79 | 1,234 m | 32.2247, 35.2460 |
| 6 | عسكر القديم (Old Askar, east) | Future industrial | 0.79 | 3,058 m | 32.2237, 35.3011 |
| 7 | شارع ابراهيم عسل الدويكات (Ibrahim Asal Al-Dweikat Street) | Residential | 0.78 | 3,407 m | 32.2309, 35.3024 |
| 8 | – | Light industrial | 0.78 | 2,450 m | 32.2032, 35.2879 |
| 9 | شارع حيفا (Haifa Street) | Residential | 0.77 | 1,522 m | 32.2310, 35.2451 |
| 10 | شارع الساقية (Al-Saqiya Street) | Main commercial centre | 0.76 | 467 m | 32.2207, 35.2650 |

![Suggested sites in the app](images/app_map_en.png)

### How much the result depends on the weights

| Change | Of the ten sites, how many stay |
| --- | --- |
| Any one weight 25% higher or lower | 9 or 10 |
| All weights equal | 9 |
| Without power substation | 10 |
| Without road access | 8 |
| Without land use | 8 |
| Without distance from chargers | 6 |
| Without points of interest | 5 |
| Without population | 5 |

A site counts as staying when the new list has a site less than 500 m from it.

Small changes hardly matter. Points of interest and population matter most, and these are also two of our weaker data sets (see Limits). All ten sites are more than 3 km from the substation, so that criterion gives them nothing.

## Check in QGIS

[validate_in_qgis.py](../qgis/validate_in_qgis.py) repeats part of the analysis with QGIS's own tools on the same squares. [test_qgis_compare.py](../tests/test_qgis_compare.py) compares the two.

| Measure | Squares | Difference |
| --- | --- | --- |
| Distance to the nearest main road | 6,264 | at most 0.0005 m |
| Distance to the nearest charger | 6,264 | at most 0.0005 m |
| Excluded or not | 6,264 | none (273 in both) |

This shows the calculations are right. It does not check the input data, because both use the same layers.

![The layers and the check running in QGIS](images/form_QGIS.png)

![The comparison with QGIS](images/form_terminal.png)

To repeat it: open `data/processed/nablus.gpkg` in QGIS, then Plugins > Python Console > Show Editor, open `qgis/validate_in_qgis.py` and press Run. Then run `.venv\Scripts\python -m pytest tests/test_qgis_compare.py -s`.

## AI assistant

The assistant is a small language model (`qwen3.5:4b`) running on the user's computer through Ollama. It does not answer from its own knowledge. It calls ten tools, through a FastMCP server, and words the result.

| Question about | What happens |
| --- | --- |
| Sites, distances, counts, other weights | The model picks a tool, and the tool runs the analysis |
| Regulations | The three documents, split by article into 186 passages (each definition of a term is a passage of its own), are searched by meaning (`bge-m3`), and the model answers from the best five. A follow-up question ("and at the front door?") is searched together with the two questions before it |
| Setting up a public charger | A fixed list of steps written from regulation 7/2022, with articles cited |
| Changing a weight or a map layer | The tool makes the change, and the sidebar and map follow. The answer starts by saying what changed |

Three safeguards keep legal answers honest:

1. If no passage is close enough to the question (similarity below 0.50), the answer is "not enough information".
2. A second request to the model checks that the answer fits the question and the cited text. If it does not, the passages are tried one at a time.
3. Every legal answer shows the document, article and page it came from.

![The assistant answering in Arabic](images/app_assistant.png)

## Limits

- **Points of interest.** OpenStreetMap is incomplete in Nablus. A place with few shops on the map may have many in reality.
- **Population.** Figures are from 2017 and per town, so differences between neighbourhoods do not show. Salim's density is too high because its plan covers only 0.6 km².
- **Electricity.** We only know the location of one substation. Whether the local network can feed a charger has to be asked from the distribution company.
- **Master plans only.** Land outside the approved plans was not studied.
- **Straight-line distances.** Hills and one-way streets make real trips longer, especially in Nablus.
- **No demand data.** We found no figures on how many electric cars there are or where they drive.
- **The assistant can be wrong.** It was tuned and tested on the questions in the tests, so other wordings may work less well. Check legal answers against the cited article.
