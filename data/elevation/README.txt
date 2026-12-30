海南岛真实地貌数据说明
======================

hainan_dem.json   : 480 x 400 高程网格（米），bbox 与 data/hainan.geojson 一致
hainan_terrain.jpg : 1280 x 985 地形着色贴图（高程配色 + 山体阴影 + 100m 等高线）
hainan_mask.png    : 1280 x 985 海南岛边界透明遮罩
hainan_coast_glow.png : 1280 x 985 海岸线柔光贴图（浅水/岸线光晕）

数据来源：SRTM 90m，通过 Mapzen / AWS Terrain Tiles (Terrarium) 获取
下载地址：https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png
生成方式：取 zoom 10 瓦片，双线性采样到 480 x 400 网格（较原 240 x 200 提升 2 倍）

region_ids / region_names : 每个 DEM 顶点所属行政区索引，用于鼠标悬停时区域抬升
