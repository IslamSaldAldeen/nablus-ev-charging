import streamlit as st, folium, geopandas as gpd, asyncio
from streamlit_folium import st_folium
from fastmcp import Client
st.title("Nablus EV smoke test")
G=gpd.read_file('/tmp/feas/mcda_test.gpkg',layer='grid')
async def call(): 
    async with Client('/tmp/feas/mcp/server.py') as c: return (await c.call_tool('top_sites',{'n':5})).data
sites=asyncio.run(call())
m=folium.Map(location=[32.22,35.26],zoom_start=13)
folium.Choropleth(G[G.score>0.6].__geo_interface__ if False else G[G.score>0.6], data=None).add_to(m) if False else folium.GeoJson(G[G.score>0.6][['score','geometry']]).add_to(m)
for s in sites: folium.Marker([s['lat'],s['lon']],tooltip=str(s['score'])).add_to(m)
st_folium(m,height=500,returned_objects=[])
st.dataframe(sites)
