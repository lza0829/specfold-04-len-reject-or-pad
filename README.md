# 谱折（specfold）

时域样条频域折演观测底座。端口：观测页 `8600`，控制面 `13600`。

```bash
docker compose down -v
docker compose up -d --build
```

打开 http://127.0.0.1:8600

## 长度口径（非二的整幂次样条）

样条入库时若长度不是二的整幂次，全局只允许一种处置口径，五页必须同口径：

| 口径 | 长度拒收页 | 折演/对读/相位 | 终卷合读 |
| --- | --- | --- | --- |
| `reject`（整笔拒收） | 非法样条一律灭灯 | 不交任何频箱 | 该笔判灭 |
| `pad`（补齐再折） | 非法样条补齐后放行 | 交付补齐长度的完整频箱列，主峰落帽 | 不得无成品空过 |

- 口径总闸：`data/fixtures/len_policy.txt`（`reject` / `pad`）；也可用
  `policies/len_reject` 与 `policies/len_pad` 落点目录，或环境变量
  `SPECFOLD_LEN_POLICY` 覆盖。
- 观测页「长度拒收」提供「拨到对面口径」按钮，即 `POST /api/length/policy`；
  冷启动后结论紧贴同一口径。
- 合法（二的幂次）样条的通过判定不受口径影响。

## 验收

```bash
# 容器内
SPECFOLD_ROOT=/app python3 scripts/accept_len.py
```
