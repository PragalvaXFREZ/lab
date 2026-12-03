# patches

Reusable Talos configuration patches, applied on top of the base machine configs so common settings are defined once and shared across nodes rather than copied into each machineconfig.

`kubelet-lan-node-ip.patch.yaml` pins kubelet node traffic to the physical LAN so an overlay interface cannot replace the Kubernetes `InternalIP`.

`etcd-lan-peers.patch.yaml` pins etcd peer traffic to the physical LAN so an overlay interface cannot replace the etcd peer URL of a control plane node. Apply it before a second control plane node joins.
