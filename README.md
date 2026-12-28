# 热带酸性土壤健康专项数据库与 3D 空间可视化平台

面向热带酸性土壤酸化诊断、铝毒监测与多期采样管理需求，独立设计并实现的多源时空数据管理与 3D 可视化 Web 平台。

项目覆盖“数据标准化录入 → 暂存区审核 → 主库入库 → 多期空间诊断 → 航拍影像管理 → 智能问答 → 3D 驾驶舱展示”完整业务闭环，可作为科研课题组内部数据平台或智慧农业/数字孪生可视化原型。

> 当前仓库内置数据为模拟演示数据；接入真实数据时替换 `data/standardized/soil.parquet` 等文件即可。真实采样点坐标、航拍原图与 API Key 请勿提交到公开仓库。

---

## 核心功能

- **标准化数据契约与录入校验**：基于 Pydantic 定义土壤剖面数据模型，强制绑定 pH / CEC 测定方法、深度层次、采样日期与溯源字段。
- **暂存区—审核—入库闭环**：普通用户提交数据与照片进入 staging 暂存区；管理员/审核员通过角色权限或审核密码解锁后审核入库，并同步生成审计日志，避免脏数据污染主库。
- **多期采样时空可视化**：同一点位不同采样时间可多期共存；地图上自动做环形微偏移，避免点位完全重叠；点击样点联动剖面折线图、区域分布柱状图与多期时间趋势图。
- **交互式地图与航拍影像**：Folium 展示样点分布，悬浮弹出关键指标与航拍缩略图；支持按站点/采样时间上传或补充照片并审核迁移。
- **Vue 3 + Three.js 3D 海南岛驾驶舱**：登录页基于 GeoJSON 挤出建模生成半透明 3D 海南岛地图，带蓝青霓虹边界、UnrealBloom 泛光、OrbitControls 自由旋转缩放、区域悬停抬升、跟随式 Vue 数据弹窗与岛体透明度实时调节。
- **智能问答助手**：支持 DeepSeek/OpenAI 兼容 API 与本地规则引擎自动回退，覆盖总体概况、区域对比、条件筛选、样点详情、多期趋势与酸化改良建议。
- **实时微气象**：接入 Open-Meteo，展示采样区气温、体感温度、相对湿度、气压、风速及未来 24 小时气温/降水概率趋势；网络异常自动降级。
- **用户与主题系统**：PBKDF2-HMAC-SHA256 加盐哈希认证、角色分级、用户名与座右铭修改；支持深色科技大屏/浅色/半透明主题、背景与卡片透明度调节及亮度自适应文字。
- **数据导出**：当前筛选结果可一键导出 CSV。

---

## 技术栈

| 模块 | 技术 |
|---|---|
| 应用框架 | Python 3.11、Streamlit |
| 数据处理 | Pandas、NumPy、Pydantic v2、PyArrow |
| 存储 | Parquet、CSV、GeoPackage |
| 空间处理 | GeoPandas、Shapely |
| 2D 地图/图表 | Folium、streamlit-folium、Plotly |
| 3D 驾驶舱 | Vue 3、Three.js r160、WebGL、CSS2DRenderer、UnrealBloomPass |
| 图像处理 | Pillow |
| 用户安全 | PBKDF2-HMAC-SHA256、角色权限、审核密码 |
| 外部服务 | LLM API、Open-Meteo API、DataV 海南 GeoJSON |
| 工程化 | Git、本地化静态资源、Docker/systemd/Nginx 部署预留 |

---

## 页面布局

- **顶部**：驾驶舱标题栏、账号/主题/审核工具栏、智能问答栏
- **左侧**：全局筛选、总览 KPI、区域均值对比、采样区实时微气象
- **中间**：多期采样分布地图 + 同一点位多期/深度剖面折线图
- **右侧**：样点诊断指标卡、采样点航拍图与上传、区域分布柱状图
- **底部**：区域均值与原始数据表下载、新数据录入、暂存区审核入库
- **登录页**：Vue 3 + Three.js 半透明 3D 海南岛驾驶舱 + 登录/注册

---

## 目录结构

```text
soil-health-demo/
├── app.py                         # 主入口
├── generate_sample_data.py        # 生成模拟多期采样数据
├── requirements.txt
├── assets/                        # 本地化 ECharts / Three.js 资源
├── data/
│   ├── logo.png                   # 机构图标（按需替换）
│   ├── hainan.geojson             # 海南市县边界缓存
│   ├── elevation/                 # 高程/遮罩/地形辅助资源
│   ├── raw/soil_raw.csv           # 原始镜像
│   ├── staging/                   # 暂存区（不入库 Git）
│   ├── standardized/
│   │   ├── soil.parquet           # 标准化主库
│   │   └── soil.gpkg              # 空间图层
│   └── photos/                    # 航拍照片目录
├── .streamlit/
│   ├── config.toml
│   └── secrets.toml.example       # 密钥配置模板
└── .gitignore