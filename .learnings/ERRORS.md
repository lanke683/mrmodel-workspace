# Errors

Command failures and integration errors.

---

## 2026-09-21 — 误把 API 密钥打印到会话记录

**类别**: correction / security

**场景**: 验证 mx-data 技能的环境变量是否注入时，用了这条命令：

```bash
echo "MX_APIKEY: ${MX_APIKEY:+is set}${MX_APIKEY:-NOT set}"
```

**错在哪**: `${VAR:-默认值}` 在变量**已设置**时会展开为**变量的实际值**，而不是字面量 "NOT set"。
两个写法并列时，前半 `${VAR:+is set}` 输出 "is set"，后半 `${VAR:-NOT set}` 就把完整密钥打了出来。

**正确写法**（只判断有无，绝不展开值）：

```bash
if [ -n "$MX_APIKEY" ]; then echo "MX_APIKEY: set"; else echo "MX_APIKEY: not set"; fi
# 或
[ -n "$MX_APIKEY" ] && echo "set" || echo "not set"
```

**教训**: 检查密钥是否存在，只能用 `[ -n "$VAR" ]`。
**任何会把变量值展开的写法（`${VAR:-...}`、`echo $VAR`、`env`、`set`）都不得用于密钥类变量。**

**后果**: 密钥进入会话上下文，已建议用户轮换。
