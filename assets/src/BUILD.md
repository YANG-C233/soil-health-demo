# 三维地图打包说明

soil_map.js 是 ssets/soil_map_three.bundle.js 的源码，使用 Three.js、OrbitControls、EffectComposer 和 UnrealBloomPass。

重新打包（需要 Node.js）：

`ash
npm install three@0.160.0 esbuild
npx esbuild soil_map.js --bundle --format=iife --minify --target=es2020 --outfile=../soil_map_three.bundle.js
`

a.py 会优先内联本地 ssets/soil_map_three.bundle.js，不会在运行时访问 CDN。
