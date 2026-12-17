# 赛果三源对拍（2026-12-15 16:00）

| 关系 | OK | 冲突 | 缺失 |
|---|---|---|---|
| A(matches) ↔ B(post_match_review) | 447 | 0 | 251 |
| B(post_match_review) ↔ C(model_predictions) | 686 | 0 | 12 |

B 内部自矛盾（actual_wdl vs actual_score）：0

## 冲突明细

| match_id | A | B | B.wdl | C | 备注 |
|---|---|---|---|---|---|
