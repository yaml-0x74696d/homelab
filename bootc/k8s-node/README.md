# Build a Kubernetes node image

Run the build on `build` with rootful Podman and the Squid proxy environment. Use the digest of the AlmaLinux 10 `amd64_v2` tag you selected. Verify that Squid can reach the fixed Fedora EPEL origin for that Alma minor before building. The other RPM sources use the Alma origin, the Kubernetes CDN, and the CRI-O origin.

```bash
just k8s-image publish "$ALMA_V2_DIGEST" "$K8S_MINOR" "$REVISION" "$REGISTRY_URL" "$LAB_VALUES_FILE"
```

Set `REGISTRY_URL` to the full repository URL, including `http://` or `https://`. Use the HTTP lab registry for validation. The publisher expects anonymous manifest reads and serializes releases from the build account on `build`.

Keep `LAB_VALUES_FILE` outside the checkout. Put one literal per line with no blank lines. Include lab-only IP addresses, domains, and public keys. The publish step scans the built filesystem and stops on a match or scan failure.

The recipe resolves patches from the selected minor, runs `bootc container lint` during the build, and pushes a fresh tag in the form `v1.37-20261216.1`. Increase the revision for each rebuild on the same UTC day. The recipe prints the path to `release.json`, which records the base digest, tag, image digest, and resolved Kubernetes and CRI-O RPM versions.

## Boot a test VM

Use the release record from the publish step and pass a bootc-image-builder image reference and the test VM's [install TOML](https://osbuild.org/docs/user-guide/image-descriptions/bootc/qcow2/). Keep machine settings outside the Containerfile.

```bash
just k8s-image qcow2 "$RELEASE_JSON" "$BUILDER_IMAGE" "$INSTALL_CONFIG"
```

Import the reported qcow2 into a test VM with NoCloud metadata. Verify that the VM receives its hostname and SSH key, the guest agent responds, and `bootc status` reports the expected image. Compare `rpm -q kubeadm kubelet kubectl cri-o` with `release.json` before promotion.

For a cluster test, bind the node network to the baked `kube` zone at runtime. The image includes the lab-tested kubeadm and Cilium port rules. [Kubernetes ports](https://kubernetes.io/docs/reference/networking/ports-and-protocols/) · [Cilium firewall requirements](https://docs.cilium.io/en/stable/operations/system_requirements/#firewall-rules)

Verify Cilium readiness and cross-node pod connectivity with IPv6 disabled by the image. Apply the runtime LAN-only SSH rule and confirm that SSH works from the LAN and is blocked from outside it.
