# Changelog

## [1.20.0](https://github.com/ut-dnr-ugs/ugs-warehouse/compare/v1.19.0...v1.20.0) (2026-12-29)


### Features

* **vector:** serve Lane B DuckLake tables and time-series children ([#751](https://github.com/ut-dnr-ugs/ugs-warehouse/issues/751)) ([84c604e](https://github.com/ut-dnr-ugs/ugs-warehouse/commit/84c604e533b9154781502956ad686488d02fb16e))


### Bug Fixes

* validate geometry before statewide overview merge ([afece7b](https://github.com/ut-dnr-ugs/ugs-warehouse/commit/afece7b37af988d533d0729118e20a0f619e2f40))
* validate overview-table output, correct simplifier blamed for invalidity ([8d654da](https://github.com/ut-dnr-ugs/ugs-warehouse/commit/8d654da1214a894d7a832f70b5da6835ea0a0708))
* **viewer:** apply the Discover filters to publication full-text hits ([1d91c5e](https://github.com/ut-dnr-ugs/ugs-warehouse/commit/1d91c5e9c094d446b48f39a5ba65007650689664))
* **viewer:** limit full-text ids to pubs, key the query small, and join the ids as a semi-join ([666a8f8](https://github.com/ut-dnr-ugs/ugs-warehouse/commit/666a8f8692b34ee79f5f0a1ca6a308effa4e256b))


### Performance Improvements

* **vector:** sort related child parquet by FK and date, size row groups by bytes ([#745](https://github.com/ut-dnr-ugs/ugs-warehouse/issues/745)) ([60133f0](https://github.com/ut-dnr-ugs/ugs-warehouse/commit/60133f08375dc7c37f7d04d45dd2c1b109609281))

## [1.19.0](https://github.com/ut-dnr-ugs/ugs-warehouse/compare/v1.18.1...v1.19.0) (2026-12-09)


### Features

* **vector:** discover the gwportal mart schema ([139eda6](https://github.com/ut-dnr-ugs/ugs-warehouse/commit/139eda64cb94a09c436d701655303186d4d29b09))

## [1.18.1](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.18.0...v1.18.1) (2026-11-03)


### Bug Fixes

* **overviews:** make geometry valid before the merge, so hazards topics get overviews ([#713](https://github.com/UGS-GIO/ugs-warehouse/issues/713)) ([3133cd6](https://github.com/UGS-GIO/ugs-warehouse/commit/3133cd63306f1c6b905201a395d6bd8c5aa4252a))
* **viewer:** fix the item page's Open .json link and rebuild the STAC JSON dialog ([#708](https://github.com/UGS-GIO/ugs-warehouse/issues/708)) ([8361aa6](https://github.com/UGS-GIO/ugs-warehouse/commit/8361aa67cb26c80cbbc56da93ba437b8c706fdc8))
* **viewer:** use checkboxes instead of colored squares in the layer list ([#716](https://github.com/UGS-GIO/ugs-warehouse/issues/716)) ([4268105](https://github.com/UGS-GIO/ugs-warehouse/commit/426810599cd38acfa882b662b376f38df7019d68))


### Performance Improvements

* **archive:** write 256 KiB / 8,192-row pages and 8 MB row groups ([#712](https://github.com/UGS-GIO/ugs-warehouse/issues/712)) ([c082c7d](https://github.com/UGS-GIO/ugs-warehouse/commit/c082c7d6704850fe9a6c4281bfbc29c010609197))
* **geoservices:** run the FeatureServer on 4 vCPU ([#714](https://github.com/UGS-GIO/ugs-warehouse/issues/714)) ([86b8190](https://github.com/UGS-GIO/ugs-warehouse/commit/86b8190fc779cae6dbb4d99ecb6434b30cfc2ade))

## [1.18.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.17.0...v1.18.0) (2026-10-27)


### Features

* **vector:** merge each class's features per block in the statewide overview ([#693](https://github.com/UGS-GIO/ugs-warehouse/issues/693)) ([1f4e491](https://github.com/UGS-GIO/ugs-warehouse/commit/1f4e49116cc9a6d0fcf7ae2cd05b9a13ee17b943))


### Bug Fixes

* **deps:** bump the FeatureServer to v0.7.2 ([#690](https://github.com/UGS-GIO/ugs-warehouse/issues/690)) ([00f17c7](https://github.com/UGS-GIO/ugs-warehouse/commit/00f17c7c03303120b289089aa6b8f0160c72dd3d))

## [1.17.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.16.1...v1.17.0) (2026-10-26)


### Features

* **pubs:** write each publication's scale as a number and read more scale forms ([#679](https://github.com/UGS-GIO/ugs-warehouse/issues/679)) ([59115c0](https://github.com/UGS-GIO/ugs-warehouse/commit/59115c01f60c8926fa3804e657e5a51ccbdc823c))
* **viewer:** live, filter-aware Discover search with scannable cards and year and scale filters ([502fbcf](https://github.com/UGS-GIO/ugs-warehouse/commit/502fbcfb605e5aad72eb09ade05b65c900b78370))
* **viewer:** rework What's here, add field tools and cancel all offline downloads ([#670](https://github.com/UGS-GIO/ugs-warehouse/issues/670)) ([b042731](https://github.com/UGS-GIO/ugs-warehouse/commit/b0427313f6f40ee7b90025270f9015b84d98b492))
* **viewer:** search the map by quadrangle, coordinates, PLSS and geologic unit ([#671](https://github.com/UGS-GIO/ugs-warehouse/issues/671)) ([229ab62](https://github.com/UGS-GIO/ugs-warehouse/commit/229ab62ecc2f776ea97f267df99c77f723613977))


### Bug Fixes

* **deps:** build the FeatureServer from cloud-native-geoservices v0.7.1 ([#682](https://github.com/UGS-GIO/ugs-warehouse/issues/682)) ([7a0e32a](https://github.com/UGS-GIO/ugs-warehouse/commit/7a0e32a37882b99ee960587a22cfbdebd6ac7516))
* **vector:** skip raw layer names as item titles and fall back to the style's title ([#675](https://github.com/UGS-GIO/ugs-warehouse/issues/675)) ([58eb122](https://github.com/UGS-GIO/ugs-warehouse/commit/58eb122c2c1dc32826c57e34d7647158a1363de6))
* **viewer:** show the ImageServer link on a publication page with a COG ([#681](https://github.com/UGS-GIO/ugs-warehouse/issues/681)) ([b3a84a5](https://github.com/UGS-GIO/ugs-warehouse/commit/b3a84a5e57fba8e07945a24079fc98eff4be845d))

## [1.16.1](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.16.0...v1.16.1) (2026-10-25)


### Bug Fixes

* **cdn:** cache FeatureServer and ImageServer responses on the CDN for a week ([#662](https://github.com/UGS-GIO/ugs-warehouse/issues/662)) ([b789e9b](https://github.com/UGS-GIO/ugs-warehouse/commit/b789e9bb54ff11cd653f1245b2e1b82724b1666a))

## [1.16.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.15.1...v1.16.0) (2026-10-25)


### Features

* **cdn:** invalidate the api CDN when a layer or a server release changes ([#654](https://github.com/UGS-GIO/ugs-warehouse/issues/654)) ([102c39d](https://github.com/UGS-GIO/ugs-warehouse/commit/102c39d21ea7769e0b30917c6945081793d5c1c0))
* **mosaics:** bake each mosaic tier as a WebP COG beside its PMTiles ([#650](https://github.com/UGS-GIO/ugs-warehouse/issues/650)) ([87e9904](https://github.com/UGS-GIO/ugs-warehouse/commit/87e9904bb4df8ae33dd1251f3332376b9747d6c7))
* **viewer:** link the ArcGIS ImageServer and Map Viewer from the item endpoints panel ([#659](https://github.com/UGS-GIO/ugs-warehouse/issues/659)) ([a3e529e](https://github.com/UGS-GIO/ugs-warehouse/commit/a3e529edeef765fa2bd6250ecbb6108eed0528a8))

## [1.15.1](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.15.0...v1.15.1) (2026-10-25)


### Bug Fixes

* **deps:** build the FeatureServer and ImageServer from cloud-native-geoservices v0.7.0 ([#656](https://github.com/UGS-GIO/ugs-warehouse/issues/656)) ([2e28aca](https://github.com/UGS-GIO/ugs-warehouse/commit/2e28aca128b073078a20aa89405dafaa6235e10b))
* **deps:** build the ImageServer from cloud-native-geoservices v0.6.1 with a one-day CDN cache ([#652](https://github.com/UGS-GIO/ugs-warehouse/issues/652)) ([036eed3](https://github.com/UGS-GIO/ugs-warehouse/commit/036eed30e0dfc6ed00d3b1b62dcf047869c5a07f))

## [1.15.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.14.1...v1.15.0) (2026-10-24)


### Features

* **infra:** deploy the ArcGIS ImageServer from cloud-native-geoservices v0.6.0 ([#648](https://github.com/UGS-GIO/ugs-warehouse/issues/648)) ([0a39c0f](https://github.com/UGS-GIO/ugs-warehouse/commit/0a39c0fedbb241b833cb5a9f1db8e375016ddfd4))


### Bug Fixes

* **deps:** build the FeatureServer from cloud-native-geoservices v0.5.0 ([#646](https://github.com/UGS-GIO/ugs-warehouse/issues/646)) ([92e1ddb](https://github.com/UGS-GIO/ugs-warehouse/commit/92e1ddb676737694799a015a3e5d859b5bf26fe7))

## [1.14.1](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.14.0...v1.14.1) (2026-10-24)


### Bug Fixes

* **deps:** build the FeatureServer from cloud-native-geoservices v0.4.2 ([#643](https://github.com/UGS-GIO/ugs-warehouse/issues/643)) ([7c7d286](https://github.com/UGS-GIO/ugs-warehouse/commit/7c7d2860bfbd4180eb12acc1dd55c7e764017b31))

## [1.14.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.13.0...v1.14.0) (2026-10-24)


### Features

* **infra:** rate-limit FeatureServer cache misses and size it from the load tests ([#635](https://github.com/UGS-GIO/ugs-warehouse/issues/635)) ([6cd5e59](https://github.com/UGS-GIO/ugs-warehouse/commit/6cd5e59300def7218b92b30499abd3b8942d15d9))


### Bug Fixes

* **deps:** build the FeatureServer from cloud-native-geoservices v0.4.0 ([#641](https://github.com/UGS-GIO/ugs-warehouse/issues/641)) ([dd212b1](https://github.com/UGS-GIO/ugs-warehouse/commit/dd212b1080a98c00d56c545205fde3455e8614a0))
* **deps:** build the FeatureServer from geoparquet-featureserver v0.3.0 ([#639](https://github.com/UGS-GIO/ugs-warehouse/issues/639)) ([0af8b55](https://github.com/UGS-GIO/ugs-warehouse/commit/0af8b55c70737c55d015f967a9274caf86d41bab))

## [1.13.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.12.0...v1.13.0) (2026-10-23)


### Features

* **infra:** serve the FeatureServer at api.geology.utah.gov through the CDN ([#633](https://github.com/UGS-GIO/ugs-warehouse/issues/633)) ([2f493a0](https://github.com/UGS-GIO/ugs-warehouse/commit/2f493a07305a43ba60551cf726d244f0f393b819))

## [1.12.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.11.3...v1.12.0) (2026-10-22)


### Features

* **ingest:** write a gzipped GeoJSON copy of small vector layers ([#630](https://github.com/UGS-GIO/ugs-warehouse/issues/630)) ([6dd378f](https://github.com/UGS-GIO/ugs-warehouse/commit/6dd378f5adf4552d6f20afb8ce9566967ddb79af))
* **pubs:** publications as STAC collections with layer, table and plate items, PMTiles and related tables [ALL-6049] ([#571](https://github.com/UGS-GIO/ugs-warehouse/issues/571)) ([6e48c9a](https://github.com/UGS-GIO/ugs-warehouse/commit/6e48c9a0b5ceb70bcd56602dca70af238bab130f))


### Bug Fixes

* **ingest:** keep overview files until the published catalog stops listing them ([#627](https://github.com/UGS-GIO/ugs-warehouse/issues/627)) ([1dda75e](https://github.com/UGS-GIO/ugs-warehouse/commit/1dda75eda3af43a5bd521d67db9164969135d5e5))

## [1.11.3](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.11.2...v1.11.3) (2026-10-19)


### Performance Improvements

* **archive:** write overviews by vertex count instead of geometry bytes ([#619](https://github.com/UGS-GIO/ugs-warehouse/issues/619)) ([1e0a42f](https://github.com/UGS-GIO/ugs-warehouse/commit/1e0a42fc45d4bb46aafcebf5c1bc496992fbe9cd))

## [1.11.2](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.11.1...v1.11.2) (2026-10-19)


### Performance Improvements

* **pubs:** write publication GeoParquet with a page index and small pages ([#610](https://github.com/UGS-GIO/ugs-warehouse/issues/610)) ([daf954a](https://github.com/UGS-GIO/ugs-warehouse/commit/daf954a7eab8b16abe6017c8bb9babcaf0c5e752))

## [1.11.1](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.11.0...v1.11.1) (2026-10-19)


### Bug Fixes

* **ingest:** fold the archive writer settings into the fingerprint so a layout change rebuilds ([#608](https://github.com/UGS-GIO/ugs-warehouse/issues/608)) ([c5a7714](https://github.com/UGS-GIO/ugs-warehouse/commit/c5a77144be782ea4f1f221593d177a42ee52f19a))

## [1.11.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.10.0...v1.11.0) (2026-10-19)


### Features

* **archive:** write overview levels per drawing scale for heavy vector layers ([#603](https://github.com/UGS-GIO/ugs-warehouse/issues/603)) ([7768e9b](https://github.com/UGS-GIO/ugs-warehouse/commit/7768e9b7bcffdf967f925e55459117c00be51845))


### Bug Fixes

* **ci:** drop the unused _REGION substitution from the preview cleanup ([#600](https://github.com/UGS-GIO/ugs-warehouse/issues/600)) ([15c527f](https://github.com/UGS-GIO/ugs-warehouse/commit/15c527f0be0dea4260714327333024d01b033b5b))


### Performance Improvements

* **archive:** cap data pages at 1024 rows so bbox page-index pruning is sharp ([#602](https://github.com/UGS-GIO/ugs-warehouse/issues/602)) ([5f2b788](https://github.com/UGS-GIO/ugs-warehouse/commit/5f2b7880c40ec42f16677c475cecdaf4937668db))

## [1.10.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.9.0...v1.10.0) (2026-10-18)


### Features

* **infra:** manage the FeatureServer's Cloud Run settings in OpenTofu ([#596](https://github.com/UGS-GIO/ugs-warehouse/issues/596)) ([00976b5](https://github.com/UGS-GIO/ugs-warehouse/commit/00976b533ed6a8763a7f877b2f7ca9b13f78a6d6))


### Bug Fixes

* **geoservices:** exact spatial counts, distinct over every row, honoured spatialRel, faster spatial reads ([#594](https://github.com/UGS-GIO/ugs-warehouse/issues/594)) ([db0ea13](https://github.com/UGS-GIO/ugs-warehouse/commit/db0ea13727a4e04eca889843e75bcb93700af525))
* **geoservices:** pass a style's maxScale through to the layer ([#592](https://github.com/UGS-GIO/ugs-warehouse/issues/592)) ([20b0ec6](https://github.com/UGS-GIO/ugs-warehouse/commit/20b0ec6f5fcff46ad81a33c675cb95ce0b35b3db))

## [1.9.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.8.0...v1.9.0) (2026-10-17)


### Features

* **viewer:** replace the tiles service with ArcGIS FeatureServer links ([#584](https://github.com/UGS-GIO/ugs-warehouse/issues/584)) ([485c36b](https://github.com/UGS-GIO/ugs-warehouse/commit/485c36be1dff11bb36685124bbbb69019aa798db))


### Bug Fixes

* **featureserv:** keep a sandbox refresh from replacing prod's layer list ([#585](https://github.com/UGS-GIO/ugs-warehouse/issues/585)) ([b5cb725](https://github.com/UGS-GIO/ugs-warehouse/commit/b5cb725a3d7da9b59dce2aab1cf5c15a6f8b5c60))
* **stac:** keep the overview tolerance in items.json so the FeatureServer reads overviews ([#588](https://github.com/UGS-GIO/ugs-warehouse/issues/588)) ([748bf65](https://github.com/UGS-GIO/ugs-warehouse/commit/748bf65688b6500976bb4c8864f38a4ff8438b0b))

## [1.8.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.7.0...v1.8.0) (2026-10-16)


### Features

* **geoservices:** serve each topic as an ArcGIS FeatureServer, in Go ([#581](https://github.com/UGS-GIO/ugs-warehouse/issues/581)) ([f69c4e9](https://github.com/UGS-GIO/ugs-warehouse/commit/f69c4e9b4eb9d80731777366436bdba510e2c169))


### Performance Improvements

* **archive:** write a page index and an overview so bbox reads fetch only their pages ([#580](https://github.com/UGS-GIO/ugs-warehouse/issues/580)) ([e36de88](https://github.com/UGS-GIO/ugs-warehouse/commit/e36de886b1c398a2d0a016cf518b897fd642ca10))

## [1.7.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.6.0...v1.7.0) (2026-10-13)


### Features

* **stac:** publish each serving-topic layer as its own collection beside its item ([#564](https://github.com/UGS-GIO/ugs-warehouse/issues/564)) ([053b382](https://github.com/UGS-GIO/ugs-warehouse/commit/053b38211db5790f3f7d23149366f40c6bc15ce6))

## [1.6.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.5.0...v1.6.0) (2026-10-12)


### Features

* **viewer:** link the repo from the footer and menu, labeled with the release version ([#562](https://github.com/UGS-GIO/ugs-warehouse/issues/562)) ([9559227](https://github.com/UGS-GIO/ugs-warehouse/commit/9559227dbf919a77969d46394b1aa4971d640ab0))


### Bug Fixes

* **thumbs:** make topic thumbnails on publish and restyle, with a nightly backstop [ALL-6020] ([#364](https://github.com/UGS-GIO/ugs-warehouse/issues/364)) ([c4b6df0](https://github.com/UGS-GIO/ugs-warehouse/commit/c4b6df0b3ddcea590a1a9bcc0f38c55a1ce16c13))

## [1.5.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.4.0...v1.5.0) (2026-10-12)


### Features

* **harvest:** take a map's plate from its source raster and expand palettes before the warp [ALL-6149] ([#555](https://github.com/UGS-GIO/ugs-warehouse/issues/555)) ([a313f16](https://github.com/UGS-GIO/ugs-warehouse/commit/a313f16cfb9e06f4043a419a144bd5fc193e6a3f))

## [1.4.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.3.0...v1.4.0) (2026-10-11)


### Features

* **logging:** write JSON log lines on Cloud Run, tagged by topic ([#553](https://github.com/UGS-GIO/ugs-warehouse/issues/553)) ([693af8d](https://github.com/UGS-GIO/ugs-warehouse/commit/693af8d93214a616e4f4702688c6de03912737bd))
* **provision:** alert when the push handler cannot start the ingest job ([#547](https://github.com/UGS-GIO/ugs-warehouse/issues/547)) ([e7f08ce](https://github.com/UGS-GIO/ugs-warehouse/commit/e7f08cec37861a512acef1cb500244ab4ec18984))
* **viewer:** pick a datacube's variable and time step, kept in the URL ([#530](https://github.com/UGS-GIO/ugs-warehouse/issues/530)) ([173873f](https://github.com/UGS-GIO/ugs-warehouse/commit/173873fd1c97cd666216c0e49b06876e9e5eab24))


### Bug Fixes

* **ingest:** run one ingest per topic at a time ([#549](https://github.com/UGS-GIO/ugs-warehouse/issues/549)) ([638c6e7](https://github.com/UGS-GIO/ugs-warehouse/commit/638c6e7608026597e9107d617f4d09cd5e2d3f87))
* **source:** escape quotes in DSNs passed to ATTACH ([#546](https://github.com/UGS-GIO/ugs-warehouse/issues/546)) ([130ea6d](https://github.com/UGS-GIO/ugs-warehouse/commit/130ea6d6ff1e1dd21622bd7e37e0790890432605))
* **source:** let libpq read PGPASSWORD instead of splicing it into the DSN ([#545](https://github.com/UGS-GIO/ugs-warehouse/issues/545)) ([e414bc6](https://github.com/UGS-GIO/ugs-warehouse/commit/e414bc67ae89bf7cbb1016e2a5f759b56af50e80))

## [1.3.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.2.0...v1.3.0) (2026-10-06)


### Features

* **stac:** stamp file:size and file:checksum from object metadata ([#531](https://github.com/UGS-GIO/ugs-warehouse/issues/531)) ([4343419](https://github.com/UGS-GIO/ugs-warehouse/commit/4343419a31651dc3ef5094c10f45a9229eba4eb6))

## [1.2.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.1.0...v1.2.0) (2026-10-05)


### Features

* **viewer:** link the source on GitHub ([#526](https://github.com/UGS-GIO/ugs-warehouse/issues/526)) ([85a8820](https://github.com/UGS-GIO/ugs-warehouse/commit/85a8820ea61b5f634af707d05909204231ab0f62))


### Bug Fixes

* **viewer:** wrap item description at the map's width ([#525](https://github.com/UGS-GIO/ugs-warehouse/issues/525)) ([6b7d147](https://github.com/UGS-GIO/ugs-warehouse/commit/6b7d147662134125bbb329577d1bc937dcae1a08))

## [1.1.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v1.0.0...v1.1.0) (2026-10-05)


### Features

* **featureserv:** replace duckdb_featureserv with pygeoapi ([#502](https://github.com/UGS-GIO/ugs-warehouse/issues/502)) ([32be130](https://github.com/UGS-GIO/ugs-warehouse/commit/32be1308d1f3d4ba90145db5d289bbd42b53a7ef))
* **pubs:** extract map layers and prune stale items in the full refresh ([#490](https://github.com/UGS-GIO/ugs-warehouse/issues/490)) ([44cf203](https://github.com/UGS-GIO/ugs-warehouse/commit/44cf2034c151c7490cf1591c3ab1d509b9e8c63c))
* **pubs:** read COG asset bands and projection from the header with rio-stac ([#482](https://github.com/UGS-GIO/ugs-warehouse/issues/482)) ([ac691c7](https://github.com/UGS-GIO/ugs-warehouse/commit/ac691c7f33f220ddbdd00cd9e03d1619c8ee03e9))
* **pubs:** write pubs GeoParquet with geoparquet-io (Hilbert sort, bbox covering) ([#481](https://github.com/UGS-GIO/ugs-warehouse/issues/481)) ([69e4806](https://github.com/UGS-GIO/ugs-warehouse/commit/69e48069dcdfc7627b97e61dfe87260a2c35b32f))
* **stac:** write items.parquet with rustac for every collection ([#472](https://github.com/UGS-GIO/ugs-warehouse/issues/472)) ([317eac3](https://github.com/UGS-GIO/ugs-warehouse/commit/317eac30a9104641698b13dfd95abfb68575b342))
* **viewer:** a Settings page, and the developer reference in the Guide ([#513](https://github.com/UGS-GIO/ugs-warehouse/issues/513)) ([f13fd06](https://github.com/UGS-GIO/ugs-warehouse/commit/f13fd06a6cf2246d37dc1bee2a8b0e40fb0aa21e))
* **viewer:** make Discover the home page instead of redirecting to it ([#520](https://github.com/UGS-GIO/ugs-warehouse/issues/520)) ([af61481](https://github.com/UGS-GIO/ugs-warehouse/commit/af61481cf1d8d34f63cf76cc981c6a999a6fc4cc))
* **viewer:** redesign the layer page ([#512](https://github.com/UGS-GIO/ugs-warehouse/issues/512)) ([3ce3495](https://github.com/UGS-GIO/ugs-warehouse/commit/3ce3495d52d2a0cebf08726647ad17ec7c4621f7))
* **viewer:** replace the landing page with Discover ([#494](https://github.com/UGS-GIO/ugs-warehouse/issues/494)) ([1a7b949](https://github.com/UGS-GIO/ugs-warehouse/commit/1a7b949f70c28cac6864b5c11e9b6fcf0b68eae7))


### Bug Fixes

* **featureserv:** report the total in numberMatched ([#510](https://github.com/UGS-GIO/ugs-warehouse/issues/510)) ([453d5c9](https://github.com/UGS-GIO/ugs-warehouse/commit/453d5c9b1ae0493f5f176813a50a3960bce0a8e5))
* **harvest:** always write 8-bit COGs [ALL-6054] ([#422](https://github.com/UGS-GIO/ugs-warehouse/issues/422)) ([6f895eb](https://github.com/UGS-GIO/ugs-warehouse/commit/6f895ebadb492832e1cca803296134dff5eb3799))
* **mosaics:** write PMTiles with the Writer, skip sidecars, delete tiles as copied ([#519](https://github.com/UGS-GIO/ugs-warehouse/issues/519)) ([873bc88](https://github.com/UGS-GIO/ugs-warehouse/commit/873bc8888154617fd2b15809f6c82c0dbad73899))
* **pubs:** give an undated publication a flagged interval instead of a null date ([#487](https://github.com/UGS-GIO/ugs-warehouse/issues/487)) ([ac8b242](https://github.com/UGS-GIO/ugs-warehouse/commit/ac8b24279534eb071709d33be43aa2b8bd9b5d98))
* **pubs:** mark a publisher's plain TIFF scan as a source asset ([#486](https://github.com/UGS-GIO/ugs-warehouse/issues/486)) ([57a06cd](https://github.com/UGS-GIO/ugs-warehouse/commit/57a06cdad52bf12196de2a7ef64a25eb8941baf1))
* **pubs:** prune only orphans whose files the source still lists ([#492](https://github.com/UGS-GIO/ugs-warehouse/issues/492)) ([9f57a7e](https://github.com/UGS-GIO/ugs-warehouse/commit/9f57a7e4f1d017855e4a67be100e7bf9d8b0d813))
* **pubs:** stop re-downloading text-less PDFs and gzip the article corpus ([#500](https://github.com/UGS-GIO/ugs-warehouse/issues/500)) ([0525850](https://github.com/UGS-GIO/ugs-warehouse/commit/0525850b38863abf6e5e63b6ab25a1c15db61f19))
* read the max corner of a 3D STAC bbox in the catalog and the viewer ([#473](https://github.com/UGS-GIO/ugs-warehouse/issues/473)) ([1bfb867](https://github.com/UGS-GIO/ugs-warehouse/commit/1bfb867f42d3a615265c65feb05a49353858afcc))
* **serve:** answer HEAD on review objects like GCS does [ALL-6067] ([#438](https://github.com/UGS-GIO/ugs-warehouse/issues/438)) ([61f51e0](https://github.com/UGS-GIO/ugs-warehouse/commit/61f51e05cd85bad88e42fa10c67168576461b79c))
* **vector:** rebuild an archive written in an older GeoParquet format ([#503](https://github.com/UGS-GIO/ugs-warehouse/issues/503)) ([b515493](https://github.com/UGS-GIO/ugs-warehouse/commit/b51549311c18cb06d99c48794f894334cb2b30c0))
* **viewer:** "Clear" clears the full active layer set [ALL-5880] ([#306](https://github.com/UGS-GIO/ugs-warehouse/issues/306)) ([24925f4](https://github.com/UGS-GIO/ugs-warehouse/commit/24925f49cc5fe3194b2417792fd314fcacc00263))
* **viewer:** draw the visual COG on the map page [ALL-6090] ([#448](https://github.com/UGS-GIO/ugs-warehouse/issues/448)) ([9330a2c](https://github.com/UGS-GIO/ugs-warehouse/commit/9330a2c59e345f751d1dc522f7e2af1f1b1bff4f))
* **viewer:** find publications by series ID in Discover and list newest first [ALL-6035] ([#474](https://github.com/UGS-GIO/ugs-warehouse/issues/474)) ([22cc918](https://github.com/UGS-GIO/ugs-warehouse/commit/22cc918dadc33392a11ff721d85265f94dd30004))
* **viewer:** pass the directory to OPFS move so Safari can finish a download ([#467](https://github.com/UGS-GIO/ugs-warehouse/issues/467)) ([175440d](https://github.com/UGS-GIO/ugs-warehouse/commit/175440de09a470d4d027ca630dc95aafb27240a2))
* **viewer:** turn the item preview's 3D terrain off when toggled off [ALL-6091] ([#450](https://github.com/UGS-GIO/ugs-warehouse/issues/450)) ([c288081](https://github.com/UGS-GIO/ugs-warehouse/commit/c2880814ad30a82201d0f9a150a6545b36f0c0f0))
* **viewer:** update to maplibre-gl 6 and deck.gl 9.4 [ALL-6080] ([#445](https://github.com/UGS-GIO/ugs-warehouse/issues/445)) ([a99637e](https://github.com/UGS-GIO/ugs-warehouse/commit/a99637ed4b890bc914f58450bba4dcdd446f0152))
* **viewer:** wrap long layer names on the offline page instead of overflowing ([#516](https://github.com/UGS-GIO/ugs-warehouse/issues/516)) ([df18be7](https://github.com/UGS-GIO/ugs-warehouse/commit/df18be7fb380d44035206bfc045b179969ce6a28))


### Performance Improvements

* load the whole catalog from one root items.json ([#496](https://github.com/UGS-GIO/ugs-warehouse/issues/496)) ([1c3b206](https://github.com/UGS-GIO/ugs-warehouse/commit/1c3b20606e8b3fdd030f65c216d81fe1552edd43))
* **pubs:** publish plate thumbnails, 3D sheets and covers as small WebP [ALL-6025] ([#386](https://github.com/UGS-GIO/ugs-warehouse/issues/386)) ([8e5ff6c](https://github.com/UGS-GIO/ugs-warehouse/commit/8e5ff6c792b7d37dfdddf8001fae783daf797a4a))
* **pubs:** skip the GDAL directory listing when reading COG headers ([#483](https://github.com/UGS-GIO/ugs-warehouse/issues/483)) ([0d4267e](https://github.com/UGS-GIO/ugs-warehouse/commit/0d4267e9dd6c2764eab652f2fc9b317b42cfdec9))
* **pubs:** skip unchanged work in the full refresh ([#511](https://github.com/UGS-GIO/ugs-warehouse/issues/511)) ([8d39e40](https://github.com/UGS-GIO/ugs-warehouse/commit/8d39e404a518a01535eb2d3ac3d1dc270e202db0))

## [1.0.0](https://github.com/UGS-GIO/ugs-warehouse/compare/v0.0.1...v1.0.0) (2026-09-30)


### Miscellaneous Chores

* **release:** cut versioned releases with release-please, starting at 1.0.0 [ALL-6079] ([#439](https://github.com/UGS-GIO/ugs-warehouse/issues/439)) ([ff34deb](https://github.com/UGS-GIO/ugs-warehouse/commit/ff34debcc3a19d4babd7a2c7e2fdd034d6cfdf6f))
