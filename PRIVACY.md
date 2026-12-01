# Privacy and data handling

Applies to the commit-on-exit package published by Isaiah Kim. Updated November 30, 2026.

## Package behavior

The product reads the session transcript and git state that the host exposes to its hooks. The product has no independent collection service or telemetry. It runs git only against the remotes your repos already use. State files, including session start times, block counts, leave records and backups, stay in a local state directory.

The package does not operate a separate account system or publisher-run data collection service. Your AI assistant, model provider, package manager, browser, and any website or dependency service you choose to use have their own data-handling policies. Using this package does not change those settings or policies.

## Your control

Choose which tasks, files, and routes you authorize the host to access. Review local outputs and remove them when no longer needed. Keep secrets and private project material out of public issue reports. Files and provider histories may remain until you delete them through the relevant filesystem or service; the package does not delete those records automatically.

## Support and terms

For a question about this package, use the repository issues without including sensitive data. Permission to install, use, and privately adapt the package is governed by [LICENSE](LICENSE).
