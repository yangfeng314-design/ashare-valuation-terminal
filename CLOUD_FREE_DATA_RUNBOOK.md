# 云端免费数据抓取运行手册

1. 在 GitHub 仓库 Actions 中运行 `Free valuation backfill - Siyuan Electric`。
2. 流程先运行离线测试，再通过 BaoStock 抓取 002028 从 2016-12-09 起的日频数据。
3. 成功后下载 artifact，内含 CSV 原始数据和 JSON 质量报告。
4. PE-TTM 对应 `peTTM`，PB 对应 `pbMRQ`；静态 PE 不由该接口提供，必须留空。
5. 空结果、接口报错或缺失字段不能被解释为通过验收。覆盖率还需独立交易日历核对。
