# Hatch: add a one-container app without AI

**Web page:** https://hatch.frostbit.in ([its app file](../7-all-the-apps/hatch.yaml)). Paste an image, check
the guesses, preview, open a pull request.

**Command line:** from the top of the repo (needs Python and PyYAML):

```powershell
python hatch/hatch.py vaultwarden/server
```

A GitHub repository works too, if it has a Compose file at its top: `python hatch/hatch.py https://github.com/owner/repo`.

It asks a few questions, with its best guess in brackets. Enter accepts. Then:

1. Create the data folder on the NFS server, if it prints that step.
2. Read `git diff`.
3. Open a pull request. Merging deploys.

Add `--dry-run` to see the file without changing anything.

## Changing Hatch

After changing `hatch.py`, `web.py` or `index.html`, run `python -m unittest discover hatch`. It fails and gives
you the new `hatch/code` value to put in [the app file](../7-all-the-apps/hatch.yaml). Merging then restarts the pod.

## What it does

- Reads the ports, data folders and digest from the image's registry. It downloads and runs nothing.
- Fills in [the template](../7-all-the-apps/template/template.yaml) and writes `7-all-the-apps/<name>.yaml`.
- Adds the public name to [Validate's list](../.github/validate/rules.yaml).
- For an app with a database in its folder, makes it wait for Sync and adds it to the two stateful lists.

## What it won't do

It stops, and writes nothing, if the app needs a second container, a password or key, or access to the host.
It doesn't copy environment variables. It can't know that an app saves data in a folder its image doesn't
declare, so check the app's documentation.

## Letting the web page open pull requests

Without a token it only previews. To switch it on, you (not an agent) create a fine-grained GitHub token for
this repository only, with **Contents** and **Pull requests** read and write, and put it in the cluster:

```powershell
kubectl -n hatch create secret generic github --from-literal=token=PASTE_IT_HERE
kubectl -n hatch rollout restart deploy/deploy
```

That types the token into your shell history. To keep it in Google Secret Manager instead, as `hatch-github`,
add an `ExternalSecret` named `github` to the app file ([how](../argocd/external-secrets/README.md)).

**Know what you are giving it.** Such a token can also merge: `main` requires a passing Validate, not a review.
Anyone who took over the pod could use it to deploy to the cluster.
