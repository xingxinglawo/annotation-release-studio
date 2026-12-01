# 标注质量交付台

把已通过审核的标注任务冻结成一份可复查的交付包，适合演示审核、抽检、交付与复验。

## 第一次打开

把双人审核通过的标注数据打包，交付后还能核对是否被改动。 演示先阻断未审核任务，然后冻结两批数据，列出新增与移除。最后离线验证交付包。

[查看完整运行步骤](#运行)

## 新增功能

- 只允许审核角色建包。缺任务和未通过审核分别列出，任一存在时整批拒绝。
- 冻结任务、版本和审核履历。同名同输入可重试，同名不同输入会被拒绝。
- 以标注人分层，按种子稳定抽样。候选不够时明确显示缺额。
- 对比两版新增、移除和变更任务。下载 JSON 后，可离线核对内容与 SHA-256。

## 运行

需要 Python 3.12。在虚拟环境里执行。

```sh
python -m pip install -r requirements.txt
python verify.py
python test_delivery.py
python -m uvicorn app:app --host 127.0.0.1 --port 8023
```

另开终端执行以下命令。样例会演示未审核记录被拒绝、两版交付对比，以及每位标注人差 1 条的抽检缺额。

```sh
python demo_delivery.py
python verify_delivery.py demo-output/new.json
```

接口文档在 http://127.0.0.1:8023/docs。`PUT /deliveries/{release}` 建包，`GET /deliveries/{release}` 下载，`GET /deliveries/{release}/diff?base=旧版本` 比较。`REVIEW_DB` 可指定独立 SQLite 文件。项目采用本地模拟角色与样例数据。

验证时可以通过 `--expected` 提供单独保存的 SHA-256 回执，对比手里的包是否还是原来那份。

代码从原作品集的简历23项目1延伸。参考 DVC 将数据版本与可复现性关联的思路。 [DVC 数据与模型版本文档](https://doc.dvc.org/example-scenarios/versioning-data-and-models)
