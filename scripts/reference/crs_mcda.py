import geopandas as gpd, numpy as np, pandas as pd, time, warnings; warnings.filterwarnings('ignore')
from pyproj import CRS, Transformer
import pyproj; print('pyproj',pyproj.__version__,'PROJ',pyproj.proj_version_str)
c=CRS.from_epsg(28191); print(c.name,'| datum',c.datum.name)
for t in pyproj.transformer.TransformerGroup(28191,4326).transformers[:3]: print('  op:',t.description,'acc',t.accuracy)
D='/tmp/feas/dl/osm/'
ump=gpd.read_file('/tmp/feas/nablus_ump.esrijson'); ump['geometry']=ump.geometry.make_valid()
ump=ump.to_crs(32636)
streets=ump[ump.LandUse_Arabic.str.contains('شارع',na=False)].union_all()
city=ump.union_all()
bb=tuple(gpd.GeoSeries([city.buffer(300)],crs=32636).to_crs(4326).total_bounds)
rd=gpd.read_parquet(D+'roads.parquet',bbox=bb).to_crs(32636)
main=rd[rd.highway.isin(['primary','secondary','tertiary'])]
main=main[main.within(city)]
pts=main.geometry.apply(lambda g: g.interpolate(0.5,normalized=True))
d=pts.distance(streets); print('OSM main-road midpoints -> master-plan street polygons distance (m): median %.1f p90 %.1f n=%d'%(d.median(),d.quantile(.9),len(d)))
# mini MCDA on 100m grid
t0=time.time()
xmin,ymin,xmax,ymax=city.bounds; s=100
xs=np.arange(xmin,xmax,s); ys=np.arange(ymin,ymax,s)
from shapely.geometry import box
grid=gpd.GeoDataFrame(geometry=[box(x,y,x+s,y+s) for x in xs for y in ys],crs=32636)
grid=grid[grid.intersects(city)].reset_index(drop=True); cent=grid.centroid
poi=gpd.read_parquet(D+'poi.parquet',bbox=bb).to_crs(32636)
def dist(layer): 
    j=gpd.sjoin_nearest(gpd.GeoDataFrame(geometry=cent,crs=32636),gpd.GeoDataFrame(geometry=layer.geometry.values,crs=32636),distance_col='d'); return j.groupby(level=0).d.first()
grid['d_road']=dist(main); grid['d_fuel']=dist(poi[poi.amenity=='fuel']); grid['d_mall']=dist(poi[(poi.shop.isin(['mall','supermarket']))|(poi.amenity.isin(['university','hospital']))])
lu=gpd.sjoin(gpd.GeoDataFrame(geometry=cent,crs=32636),ump[['LandUse_Arabic','geometry']],how='left',predicate='within').groupby(level=0).LandUse_Arabic.first()
grid['lu']=lu
def norm_inv(x,maxd): return (1-np.clip(x/maxd,0,1))
lus=grid.lu.fillna('')
grid['s_lu']=np.select([lus.str.contains('تجاري|مركز'),lus.str.contains('صناع'),lus.str.contains('سكن'),lus.str.contains('مباني عامة')],[1.0,0.7,0.5,0.8],0.0)
grid['excluded']=lus.str.contains('مقابر|أثار|اثار|حرم واد|زراعية|خضراء|حديقة')|(grid.d_fuel<6)
grid['score']=(0.35*norm_inv(grid.d_road,500)+0.25*norm_inv(grid.d_mall,1000)+0.25*grid.s_lu+0.15*(np.clip(grid.d_fuel/1000,0,1)))*(~grid.excluded)
print('grid cells',len(grid),'time %.1fs'%(time.time()-t0)); print(grid.score.describe().round(3).to_string())
grid.to_crs(4326).to_file('/tmp/feas/mcda_test.gpkg',layer='grid',driver='GPKG'); print('gpkg written')
