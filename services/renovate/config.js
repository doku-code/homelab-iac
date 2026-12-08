// Global configuration of the Renovate CronJob (TASK-054). Repository behaviour (schedule, labels, pull requests only)
// lives in the presets of doku-platform/renovate-config; this file says where Renovate runs, as whom, and on
// which repositories. No secret here: RENOVATE_TOKEN comes from the Secret renovate-token.
const forgejo = 'git.doku-lab.net';
const token = process.env.RENOVATE_TOKEN; // harness:allow-secret-pattern (a name: the value comes from the Secret)

module.exports = {
  platform: 'forgejo',
  endpoint: `https://${forgejo}/api/v1/`,
  gitAuthor: 'doku-renovate <doku-renovate@doku-lab.net>',
  username: 'doku-renovate',

  // Explicit onboarding: only these repositories, each needs its own renovate.json (onboarding pull request).
  autodiscover: false,
  repositories: [
    'Homelab/homelab-iac',
    'doku-automation/doku-secrets-sdk',
    'doku-automation/doku-netbox-sdk',
    'doku-automation/doku-plane-sdk',
    'doku-platform/renovate-config',
  ],
  onboarding: true,
  requireConfig: 'required',
  onboardingConfig: {
    $schema: 'https://docs.renovatebot.com/renovate-schema.json',
    extends: ['local>doku-platform/renovate-config#v1.2.0'],
  },

  // The run's report (dependencies, proposed updates, branches and their results) for the container versions of the
  // CronJob (versions.py, TASK-131). On the emptyDir report, the only volume versions shares: gone with the pod.
  reportType: 'file',
  reportPath: '/tmp/report/report.json',

  // Nothing from a repository is executed: no post-upgrade commands.
  allowedCommands: [],
  repositoryCache: 'enabled',
  cacheDir: '/tmp/renovate/cache',

  // Forgejo is the only internal host Renovate talks to (platform API, Git, PyPI and OCI registries, tags of
  // actions hosted there). It is named here with allowInternal so that internalHostAccess=block (the default
  // of a later major; warn in 45) keeps working.
  hostRules: [
    { matchHost: forgejo, hostType: 'forgejo', token, allowInternal: true },
    { matchHost: `https://${forgejo}/api/packages/`, hostType: 'pypi', username: 'doku-renovate', password: token, allowInternal: true },
    { matchHost: forgejo, hostType: 'docker', username: 'doku-renovate', password: token, allowInternal: true },
  ],
};
