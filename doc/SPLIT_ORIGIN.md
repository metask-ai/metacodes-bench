# Split Origin

This repository (`metask-ai/metacodes-bench`) was split out of `metask-ai/metacodes`
preserving the full git history of `bench/`.

- **Source repository**: `https://github.com/metask-ai/metacodes`
- **Source base commit**: `b3f708b0c03c56974b7a17675b71e8f84fcecf4f`
- **Extraction command**: `uvx git-filter-repo --path bench/ --force`
- **Preserved commits**: 75

## Commit map (`source SHA` -> `metacodes-bench SHA`)

| Source SHA | Bench SHA | Subject |
|---|---|---|
| `029a715bd1706bdf906656cb7203a94b117390b6` | `0f97cb375e26249e99ba9783971ff53226ffd2cc` | build(ci): run test_bench_setup's classes on separate bench workers (#968) |
| `070e5d55b3093e79089f6af7153f5c66bce446e1` | `aef2731a23e1743682031c8622034f68a94f6bdf` | feat(bench): 将评测重跑改为原地复用作业并支持全局自动重跑 (#1358) |
| `08667ccf965218346ce61260ff7aa4dc9499baf4` | `4edd4319cc10cfaac749332eaf2e814a603c84df` | fix(bench): 按评测集独立展示 Profile 分数 (#1150) |
| `0c9d0509a1e2a5defa5d3b757b002bd2bb926ac0` | `3346ea978b72af7d39d9708c29a693bbe428d6b7` | fix(bench): 网关缓存 nodejs.org 和 downloads.claude.ai，nvm 改为下载脚本，现场安装 harness 不再每个容器各下一遍 (#1054) |
| `0f92e9f11006e9a3b78babdc00c3fcbdf7023737` | `ee4264f9d9fd2d4f7be5491be043679f68a89101` | feat(bench): run WorkBuddy suites with Claude Code (#980) |
| `1122a739b645ba4aefe0a2da7ce6ad6c6d73cc99` | `f71067c73b9638acb6989ea306a1f1dee87c46d7` | fix(bench): metacodes 超时被杀的 trial 保留 trajectory 和真实轮次、工具调用数 (#1206) |
| `131c22523f4ce5ae9c514f1cfbe7b664287ddb78` | `5bc3ff4a5898cb9a6ee63d683419917c620ffa18` | fix(cli): keep a stored Metask sign-in for `metacodes login` without a terminal (#1053) (#1321) |
| `13a426d7f1d3a66144f95bbdd381f196ec523753` | `1c689de500d7faf28de0fa56510a5df5d64d9efa` | fix(bench): wait for answers in progress before the download cache stores its counters (#989) (#992) |
| `176e6d12d56e6cc9ffc9f969135a73cdceec1268` | `874681bbe764bbc348bb2cd935c729b8821b4407` | fix(bench): 同一模型支持多种通信协议 (#1142) |
| `1979a84cf04c3463c43909ecd5aab15a881640d5` | `893df32794e376fc06afabbb2b5f11e1ca07c78d` | refactor(bench): move the Bench platform to bench/ (#956) |
| `1bc61d62a77bad438775ac45a60719d681b710aa` | `6c183c648046ab5ff61cb6dcbce98280841a7c21` | feat(bench): metacodes-bench trace --explain 用本机 metacodes 按固定评判标准分析轨迹卡片 (#1209) |
| `1ed6ae3518026c38767ac0c53cfb0bd25aae1189` | `5e9e4c7c0f805ad76cbcba65eaf48751633bf137` | fix(bench): 三方 harness 改用 --api-key-name 启动 Harbor，WorkBuddy 挂载镜像改用短前缀 (#999) |
| `2012e407bf34b0b32f2852560dfff7d16570cfea` | `6e4aad9817b91de41fa91812ea7d246e495c2b73` | perf(bench): 工作台读库合并往返，点开 Profile 不再等十秒 (#1030) |
| `21310f1776a45ddc1f7e40a4d2492a6746f8d89d` | `702f7eb8a66db8eb4a8018a95d8b1d2d80cd1674` | feat(bench): queue one submission on several harnesses (#963) |
| `2347c8cf8b8d21930269711fbb20a455d5c58873` | `daf0c2d4a5679bed260d87d3711215f58440f5a2` | feat(runner): 发布单元带上 metacodes-runner，bench 可切换到运行器 (#1038) |
| `280e57f2973762b13a0088dfe64d7c44cd4e0de7` | `7c92dfb56d67611770a80148d5e438225df19a65` | feat(bench): 重构 Harbor Bench Viewer 信息架构与诊断指标展示 |
| `307e27beebf2546eea89a002eb7b50f187e57d1b` | `4e90901f614ddd2b90f184a74765d6196ee4d13c` | refactor(bench): 将 harness 的 agent 设置定义收拢到注册表 (#1101) |
| `343f74ce3edc8f89bf934d2cfcaa599166cd1a1f` | `c7f867edff88cb367dc19580931e94db0b474a54` | fix(bench): 支持带路径前缀的 Provider 直连 (#1140) |
| `34fc510f4685cf8d692d171ede27db3a4a95ddb2` | `aa08612e248a55a19240d57059fbfe001a359b4a` | feat(bench): lay out the run form as numbered steps with a summary bar (#975) |
| `36951cdaab56771d97ed1479f2c46e864fba273f` | `9fd872619c793236deeffe92399fe7f3ad033e82` | feat(bench): 拆分 Agent / Harness 能力指标与 Provider 模型服务指标 (#1215) |
| `3987f7d92d174f56154d15f361e5847b98000a2a` | `9a8cb149c7fd622313168328b7a4fd8be2270e8e` | feat(bench): 按沙箱登记缓存网关的网络策略 |
| `3f78729ba52e4c633b7535b0f776ddc6c1451e08` | `6d1903ca5e02e6e1a77562f8da8e3c0d9c82589b` | fix(bench): 统一轨迹对比的作业读取与步骤标签 (#1100) |
| `42dafc280ae18f71c54289b76ec50a59e3ac382e` | `35372fa92ac3fd3d3495c80421c66dca8c16cb4b` | fix(bench): 统一 Provider 协议地址并保留重复导入的路径前缀 |
| `4bfe2e24e0b91c4bed31d0ceb323d52edd61e55b` | `d008b599b4a57503d6eb9d25db8f38666f64845a` | test(bench): 回收线程结束后重读停止回执 (#1064) |
| `4c8c908b0fdf30b49b76f20da3fbf080d9ebf1ef` | `0a32ae6f4d59aa7f7f99876e3a367d0ce25b4f59` | fix(bench): 修复工作台重启后 Profile 队列卡死与孤立运行未认领问题 (#1271) |
| `4f3b60ad227f4574ca130daa060145f058406fea` | `37331a299de9b481206f8a5f61c26b1559f2386e` | feat(bench): share cache gateways across machines as parent and siblings (#967) |
| `506be6fcec81b13e54846c46516ea93b415207b1` | `f57033c658d32ba480bf446fecf9ce1764e54ea8` | feat(bench): pull images through the cache gateway (#987) |
| `536015970c484506f11e49568e452a368e0a2df7` | `49a0f30e55ebffd8e917805fc6f43aed3a3e837d` | fix(bench): 三方 harness 的 relay 参数不再进入 Harbor 的选项校验 (#1008) |
| `55fe84ac4dee39dfd83085c94b3c22b34ec306fb` | `6e3590c8e0a7c7dc67ad347cdd23cded56963f33` | feat(bench): 自动同步官方榜单并补齐主力评测选题入口 (#1332) |
| `571072378cbcd35e0e2ae83e9555743c702c4aba` | `2166b98a62c1b5970b24fbce748ac9c8cd3d825c` | feat(bench): fold builds that are neither current nor chosen in the version picker (#979) |
| `5774eb2fdb4cebe30d0480dc3cc7f0f85d57506b` | `c2db33380f8afe053dd77fe9a154def424a1eb69` | fix(bench): WorkBuddy 按表配置 harness 并拒绝未登记名称 |
| `58fca5d6edc6eacfae49ec371c07f352dab957e6` | `2b9ad2bf7d40a6c12d378ae61f324ab2f22f118d` | feat(bench): send every task-container download through a cache gateway (#951) |
| `638d1372baab460de209e08c4b126c9ef94ec048` | `7d3aa0caea4327683a0df851bb81e5df9e6d2809` | feat(bench): Profile 页默认展示聚合数据并拆分独立作业逐任务页 (#1369) |
| `64f77ec76e533a7204f12a1bad1296728c28efe7` | `637d77ab4d3682bf1635c3191281d328d15ba6f8` | fix(bench): drain the body before the relay refuses, and pick the profile error by run (#1007) |
| `69d45de4892ee91b0cc179c3bda0f5af6451f644` | `f46d135c61fcf27980f3cbc178bb792c5c06ab10` | feat(bench): 支持跨 harness 与同 harness 多次尝试的多维 trace 泳道并排对比 (#1022) |
| `6d5c16624a9eae55fc77138f54046a31b51f9e41` | `7c4c149eed50905fc7a5679b7599c33f32668741` | feat(bench): 缓存网关兼容 containerd 的代理认证 |
| `70b7d471dee838299f6a93790a768071a3f718aa` | `cbd0044b5238df2b73f587508e9275e20c25e3db` | feat(bench): Pi profile 可设置单次回复最多输出 token (#1207) |
| `70dd662010d38e859c9f8c8859538d4fd51b6132` | `0bf21298dd5ee660d892950160e3b560e19ea19a` | feat(bench): harness profile 冻结 agent 设置，Claude Code 默认采用 WorkBuddy 的启动配置 (#1085) |
| `74a2b21925d1f852d3d0a4549522c3edae0ab2ed` | `58bc03646f06f06f7533c0a0c974c8d0afda95aa` | refactor(bench): bench 不再嵌入 CLI，成为可独立安装运行的 metacodes-bench 包 (#1023) |
| `7b43f3c997c4d6f0bbf9cb9f4bbd4f52bbd46e81` | `25e271c406eee998ba40fa5b1d2db85607f097f6` | feat(bench): show test scores on the profile page (#962) |
| `7c24b0ac7046a54f664c4edb6647ba2777a0d936` | `c3864d7ab3ae89f87e1b781c2bb2e0fcfd3c24c1` | fix(bench): viewer 由数据库推送变化，只重读变化的作业，后台标签页不同步 (#1083) |
| `808f0331fefa8eab449cf2f0f4cc379f8f53f7ba` | `05abb056f18111371d70c3f2fabb49757c63b156` | fix(bench): 三方 harness 在执行机上按版本只装一次，不再在每个题目容器里联网安装 (#1052) |
| `886d555688c994a3beeaeeff7d595fc92488971a` | `e64276e4273bafd779d88cf6d46d6243bf92e5c4` | fix(bench): relay 改用由自身 CA 签发的服务端证书，修复 Codex 握手失败 (#1013) |
| `8a83a9135a1cc69700588e53a6c5c8440383dc37` | `b7205bbd0016d3aeba12a07829642f2569516c00` | fix(bench): read a leftover Windows process's command line through its handle (#1002) |
| `8f4163e2f589bcad6ff80ab8561659d44b659eee` | `4f50fa6373028d8bf9f6820eee633c93a4034071` | fix(bench): 补齐独立 WorkBuddy trace 和 overlay 测试 (#1056) |
| `9141dc5ffc7ed6fdf9d72621bb5654d1dd2b558b` | `1477f97ba88e5f9c1380326ff151939a6cd34264` | feat(bench): 升级跨轨迹对比页动作语义解析与多维对比视图 (#1362) |
| `94841540ec81117c6d5b98b3f9c1dadd0b1d816f` | `2535bc8240be500f09110ce686a742bfc5ac770e` | fix(bench): 修复首页创建作业按钮刷新时闪烁 |
| `a0533d137fc79f7f3194a52f82d41097ab7f8ceb` | `ce582e227b814ad3775ae870019d3dd8c88ee113` | feat(bench): 支持按评测集选择独立评委模型 (#1343) |
| `a06459f7ad9ce0e048059dafdb7d61077d430810` | `4ce562c3b038e22c395986d6b510d2ad9173cc83` | feat(bench): pick another harness's version from its npm releases (#973) |
| `a0c608a4da1e08867ff3fe8bbb7b3073d057aa1a` | `aa7c1bbf86991b690c69c0e6036bfcd4eee315f3` | fix(bench): 从本地评测目录移除私有 FrontierCode-AA 2.0 (#1342) |
| `a1b4f9300f50769d4294cd7c3d9b8be9e0f87662` | `ccd443f11acecc7c1420451273b8a1f29a37cf33` | fix(bench): 精简 Profile 详情页的默认指标展示 (#1345) |
| `a26f181d2ee3f9e1104288f5aa2d7fffe951296f` | `46d6cc57ae3271fdd121b97c869139e6dce2a7bb` | feat(bench): trial 症状标签与 metacodes-bench trace 轨迹卡片 (#1208) |
| `a7500b6778bc40ca66506c401c667026385c4f9e` | `85cf9c9e1cd9743d5f2bcadc90996c0273e5dc7c` | fix(bench): 停服时中断后台同步并限制关库等待超时 (#1372) |
| `a921a218cbb33035c2f65f700c873e7d160b8f7e` | `bfe26e431c4c95a5baad5ab183a78057d407c92a` | fix(bench): 允许 LLM 评委使用导入的 Provider |
| `a9f6f01c585abc3c1dc020cd3275ebaa9429056c` | `c74131f63c22024a2e89b2aebae679e9cd14608b` | fix(bench): keep each cache block's table inside its column on the monitor page (#966) |
| `b3f708b0c03c56974b7a17675b71e8f84fcecf4f` | `79719d6b08285d15ab7792af555488fa8b065004` | feat(bench): 默认通过 metacodes-runner 直接评测 AgentCore 产物 (#1371) |
| `b4b46604d1c2d848219905e698b563834e9f14df` | `b971ab27921d883ecaa73bdfad46e0e7d81273bf` | perf(bench): 作业列表和榜单一次读出全部作业，不再逐个查库 (#1058) |
| `b4c885d4345accad4ecacf684025f83d2c342bd5` | `1a98f18783dda602c14dd1e66484445522df01ae` | fix(bench): 为 Harbor 登记实际模型中转地址 |
| `be99452a88c1bdd4d8d7b508a90469aaadf6e47b` | `78154f67f92d5f0b3472d8681ba3abb980f8e8fc` | fix(bench): SSH 节点不再把 Claude Code 的 settings JSON 当成路径补全 (#1098) |
| `c07c005956d29a0efd0fa38388b371f90b97954a` | `09db9fd9d6474ad17d22743b3926a6a526e16d8c` | feat(bench): 让 Codex CLI 和 Pi 也能跑 WorkBuddy 评测集，WorkBuddy 改动只跑 Bench 相关 CI (#985) |
| `c0cff62c7ee949022e99d3f07bdb8bc4bbdbeea2` | `a920faaa38165332b3708707a8d1dc56010884de` | fix(bench): 统一缓存网关配置并补齐监控漂移检查 (#1001) |
| `c62c7b28aabae7b01cb6c1a44684567c0c56ccc6` | `eb18d429d7d551e6d4f2cc8761c3190ce502c607` | feat(bench): 所有排队的 Profile 同时运行，并发数改为工作台全局设置 (#996) |
| `c8cdcfe76b26a6a823b4d16bb22d23838ad4c829` | `44f9c5c576efc91101604a6d61c09aa149c19220` | feat(bench): reuse the executor's download and apt caches from the cache gateway (#974) |
| `cb0053bb7ee9f0dc4e35bb125828acdd99f8d928` | `4d44ff4b260ef4aae10c9ff8bbf690d8770e45ce` | fix(bench): 显式标记 SSH 命令中的路径参数 |
| `d144dce736889bc843824dacf70a7776285d1a2a` | `4cdb8177afec6e1c98e401d3a67b06034adf6040` | refactor(bench): 统一 Harbor relay 参数与环境接线 (#1153) |
| `d156f0fb0d23e6ca9e30e66a3705f115742c178d` | `46641970838f916c5964d4f57aaf492e109d250f` | feat(bench): 首页按 Agent 展示运行队列与分评测集成绩 (#1337) |
| `d199e30e860972c5df57c3cf339c6221f162208e` | `e65bee098bfa77059a352f9d9d2878e7fa278d9c` | feat(bench): share a profile's concurrency across its datasets (#957) |
| `db42542e50fa78dc14ca4e8024b807453b242696` | `78218faaf8809285d7282c34c979eca228f0232d` | fix(bench): detect stale gateway parent domains and reject cycles (#969) |
| `df1deaf39efc62475c24b60c2145c7ef43b6e9fe` | `c893f5c8329876ca8f6cc5e209b60a16f9d0e77c` | feat(bench): 重构评测集一主一辅分类、补齐四支柱与同模型跨 Harness 对照榜 (#1216) |
| `e76c8a2091cfb76968f489acacb00e68667c31ce` | `0fd808f016d437ad462a2076d52a006253a8aee1` | feat(bench): 无横向滚动总览与目标导向的指标诊断及一键下钻 |
| `f6b135b4d3a2ac0a34fb5800cd0ddb6e20fdfc55` | `d461c1c11dd25ef8eda0d1a67eaa55885dd73476` | feat(bench): 增加主力评测指数与智能体对照榜 (#1325) |
| `f9fd444789b19cd9a62f7ea790a261731fbbc942` | `6be9afeb7d5ab89de78710c1ac657097a103a87b` | feat(bench): WorkBuddy 评测集改由我们的 Harbor 0.26 直接运行，删除 run.sh 路径和特判 (#1094) |
| `fcad0eff5e9ac3e540373bd960af6bcd49a01707` | `c69bbc4e34914358094873264e16ac2941a230b1` | feat(bench): 缓存网关作为 OpenSandbox 沙箱的出口网关（带令牌鉴权的转发入口） (#991) |
| `fda202db1bb9fee7ed00332052bc5717cf180ec5` | `e87ba4c1dfabcd55dff611d7c4577c3cdce71c04` | test(bench): compare the full runtime tree with embedded assets |
| `fe47716783a89a80f21d78160e16567eb71334d8` | `e8190918583da0e2fecf1ef1d69911fb0646cc4a` | feat(bench): 支持在新建评测页直接准备与配置本地数据集并消除重复报错 (#1227) |
