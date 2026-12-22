# Reporting a security issue

If you find a way to expose credentials, leak a private query, bypass model budgets or overwrite files, please keep the details private.

1. Revoke any exposed key with its provider. Removing a file from the latest commit does not remove earlier copies.
2. Open the repository's [Security tab](https://github.com/dezhi-research/ResearchGraph-AI-Public/security). Use **Report a vulnerability** if available. Otherwise open a public issue asking for a private contact channel, without technical details.
3. In the private report, include the version, OS, impact and a small reproduction using fictional input. Remove account names, tokens, paths, raw requests, local databases and real research interests.

The project is in development. Please check the latest main branch when it is safe to do so. Reports and logs can reveal research topics even after credential redaction.

## Local workbench

Launch the studio only on a trusted computer. Keep the private launch link out of screenshots and logs. Closing a tab does not stop the local process. Stop it with Ctrl+C in its terminal. The browser receives model readiness flags, never environment credentials. Treat notes, local settings and reports as private data.

## 中文

发现泄密、预算绕过、文件覆盖等问题时，请先撤销可能泄露的密钥。优先通过仓库 Security 页面私下报告。若没有私下报告入口，请仅在 Issue 中请求私下联系，勿公开漏洞细节。用虚构数据复现，移除账号、密钥、本机路径、原始请求和真实研究兴趣。
