# Security policy

Report suspected issues privately to the repository owner through a private vulnerability report when repository hosting supports it, or through a private channel you already have with the maintainer. Include the affected version, impact, and the smallest safe local reproduction. Remove credentials, personal data and private website contents from the report. If a deployed instance is affected, contact its operator.

The project expects exact HTTPS origins and strong infrastructure credentials in production. Keep PostgreSQL, Valkey, Ollama and the metrics endpoint private. Use per-instance operator-generated credentials. Refer to the audit for the browser proxy boundary, database ownership, external delivery behavior, and local AI restrictions.

- [Production readiness audit](docs/architecture/production-readiness-audit.md)
- [Authentication](docs/security/authentication.md)
- [Authorization](docs/security/authorization.md)
- [Workflow security](docs/security/workflow-security.md)
