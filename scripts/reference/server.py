from fastmcp import FastMCP
import geopandas as gpd
mcp=FastMCP("nablus-ev")
G=gpd.read_file('/tmp/feas/mcda_test.gpkg',layer='grid')
@mcp.tool
def top_sites(n: int = 5) -> list[dict]:
    """Return the top N candidate EV charger cells in Nablus ranked by MCDA score."""
    t=G.nlargest(n,'score'); c=t.geometry.centroid
    return [{"rank":i+1,"lat":round(p.y,5),"lon":round(p.x,5),"score":round(s,3),"landuse":lu} for i,(p,s,lu) in enumerate(zip(c,t.score,t.lu))]
if __name__=="__main__": mcp.run()
