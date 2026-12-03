# schematics

[Image Factory](https://www.talos.dev/latest/learn-more/image-factory/) schematics: the declarative description of what goes into a Talos boot image, including system extensions and kernel arguments. The schematic is the source; the resulting image ID and installer reference are derived from it.

| Node | Schematic | Talos v1.12.11 installer |
| --- | --- | --- |
| `talos-opt-7040` | `baremetal-longhorn.yaml` | `factory.talos.dev/metal-installer/012427dcde4d2c4eff11f55adf2f20679292fcdffb76b5700dd022c813908b07:v1.12.11` |
| `talos-lqv-w4u` | `nvidia-lts-longhorn.yaml` | `factory.talos.dev/metal-installer/65029c1c5bd8246ac7598e17066308059df50bc7e751040850c6ea3a05ee1bb4:v1.12.11` |

An upgrade to a new schematic replaces the whole extension set, so each schematic lists every extension its node needs. Image Factory resolves every extension to the build that matches the Talos version in the installer reference. To get the ID of a schematic, POST the file to `https://factory.talos.dev/schematics`. The order of the extensions changes the ID.

These are the Tailscale-only images. During the move from NetBird, the nodes run overlap images that carry both extensions. Their IDs are in [`../tailscale/`](../tailscale) and in [ADR 0009](../../docs/decisions/0009-tailscale-remote-access.md).
