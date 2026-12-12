# Roadmap

What's open, most important first. Done items are deleted, not ticked:
`git log` and [operations/incidents.md](operations/incidents.md) are the history.

## Security
1. **Bake Nixpacks into a builder image** pinned by digest, so builds stop downloading it (it is already a pinned, checksummed release).
2. **Trim Kaniko's capabilities** to what it needs, verified with a test build of each builder type.


## Reliability
3. **Alerts when the relay itself is down.** Alerts can go to Telegram and email, but both through `alert-relay`; an Alertmanager email receiver (or a dead man's switch) would cover the relay too.
4. **High availability** when it matters: nodes in more than one zone, Cloud SQL HA, Memorystore instead of in-cluster Redis.
5. **Keep metrics across rebuilds.** Remote-write Prometheus somewhere outside the cluster, or accept that history resets daily.

## Product
6. **Custom domains** for user apps.
7. **Opt-in app metrics.** Today an app's own `/metrics` is never collected: tenant pods carry `prometheus.io/scrape` annotations, but the Prometheus install has no scrape config that reads them (it only uses ServiceMonitors and PodMonitors). The project page's traffic, errors and resources come from Envoy and the kubelet instead. Add a PodMonitor for apps that declare metrics (for example in `shipzen.yaml`), so apps without it don't show as down targets.
