# Awesome Blender: an audit, and how to build something better

This audit looks at [agmmnn/awesome-blender](https://github.com/agmmnn/awesome-blender) as of December 6, 2026, and turns what it found into a plan for blender-mcp. The numbers come from the list's own published data and from public APIs. The method is at the end, so the numbers can be checked again later.

## The short version

- awesome-blender is a well-run list. Its links work, almost nothing in it is archived, and it already has a website, an RSS feed, and an `llms.txt` for AI tools. Copying it would not be better.
- It cannot tell you whether a tool works in *your* Blender, what the tool is allowed to touch, or what license it really has. It also cannot do anything: you read it, then install and learn each tool by hand.
- blender-mcp already runs inside Blender. That is the opening: a catalog that knows your Blender version, checks tools against it, installs them when you say yes, and lets the AI use them. Not a second list, but a list that acts.

## What awesome-blender is

| | |
| --- | --- |
| Entries | 598 in 44 categories: Add-ons 153, AI & MCP 43, Resources 133, Standalone 77, Tutorials 80, Social 112 |
| Links | 807 unique URLs: 215 on GitHub, 110 on YouTube, 482 elsewhere |
| Code | 205 GitHub repositories and 54 extensions from extensions.blender.org |
| Popularity | 7,876 stars and 505 forks; changes land almost daily |
| License | CC0, so its data can be reused |

How it is built:

- `README.md` is the database. Contributors add one line per entry, with badges for license and price.
- `web/scripts/build_catalog.py`, a 73 KB script, parses the README into `catalog.json`. The website ([awesome-blender.vercel.app](https://awesome-blender.vercel.app), Vite and React), the RSS feed, `RECENT.md`, the Chinese README, `llms.txt`, and per-section Markdown for AI tools are all generated from it.
- GitHub Actions check formatting (Prettier) and the new links in each pull request (lychee). Each Sunday they check all links, except sites that block automated checks such as YouTube and most marketplaces, and refresh stars and last-push dates.
- [CONTRIBUTING.md](https://github.com/agmmnn/awesome-blender/blob/master/CONTRIBUTING.md) sets the scope: open source first, paid tools only when widely recognized, no brand-new repositories, no 2.79-era scripts, one resource per pull request.

## Findings

### What it does well

- **Links are healthy.** None of the 807 URLs is confirmed dead.
  - YouTube, checked through YouTube's oEmbed endpoint: 107 of 110 are fine. The other three are a video that cannot be embedded and two playlist pages that refuse non-browser clients.
  - Other sites: 455 of 482 answered. 22 refused automated requests (403), 2 rate-limited, 2 dropped the connection, and 1 page is gone (one ArtStation store page).
- **It is current.** Of 205 repositories, 1 is archived, 26 (12%) have had no push in two years, and 11 (5%) none in three.
- **Clear rules, checked by CI.** A contributor knows what is accepted and how to format it.
- **It is already AI-readable**, through `llms.txt`, `llms-full.txt`, and Markdown per section.

### Gaps

1. **Nothing records which Blender versions a tool works with.** CONTRIBUTING asks for "Blender 3.6 LTS / 4.x+", but the data has no version field, and Blender is at 5.2.
   - For the 54 extensions, Blender's platform knows. One of them, Bonsai (formerly BlenderBIM), supports only Blender versions below 5.1.
   - 63 add-ons are listed only by GitHub repository, and for those nobody records it. In the Add-ons section, 17 of 101 repositories have had no push in two years, including fSpy (4 years), Sprytile (3 years, minimum Blender 2.80), and Modifier List (3 years). They may still work. The list cannot say.
2. **License data is thin, and sometimes wrong.**
   - 66 of 205 repositories (32%) have no license GitHub can identify: 28 have none, 38 have one it does not recognize.
   - 70 repositories have a clear license on GitHub but no license badge in the list.
   - 4 badges contradict the repository: NodeToPython (listed MIT, repository GPL-3.0), LuxCore (GPL, Apache-2.0), MCP for Blender (MIT, GPL-3.0), and craft-launcher (MIT, Apache-2.0).
3. **No safety information.** Extensions declare what they can access. Across the platform, 70 extensions ask for network access and 559 for files. The list shows none of this.
4. **No proof that anything loads.** Links are checked; tools are not. A link that answers 200 can lead to an add-on that fails to enable.
5. **The README is the database.** Every new field needs new Markdown syntax and more parsing. Version range, status, permissions, and alternatives do not fit in a one-line entry.
6. **It covers only what it curates.** extensions.blender.org has 1,420 add-ons, and the list links 54. That is by design, since curation is the point, but nothing helps you search the rest by the same standards.
7. **It is read-only.** You browse, then install and learn each tool by hand.
8. **Releases are not shown.** 55 repositories (26%) have never published a release.

## The idea: a list that acts

awesome-blender answers *what exists?* blender-mcp can answer *what works in my Blender, what does it touch, and can you set it up for me?*, because it runs inside Blender.

| | awesome-blender | blender-mcp catalog |
| --- | --- | --- |
| Find a tool | Read the page or the website | Ask: *"Find a free add-on for scattering rocks that works in my Blender."* |
| Compatibility | Not recorded | The platform's version range, plus a weekly load test in headless Blender |
| License | Badge typed by hand | SPDX identifier from the platform or GitHub, with mismatches flagged |
| Safety | Not shown | Declared permissions, shown before installing |
| Status | Stars and last push | Computed: active, quiet, stale, archived, or incompatible |
| Install | By hand | From extensions.blender.org, only with Blender's Online Access on and the user's approval |
| Use | Learn the add-on | The model calls the add-on's operators as tools |

**Do not compete on curation; reuse it.** awesome-blender's `catalog.json` is CC0. Import it as one signal, *listed in awesome-blender*, and credit it.

## Architecture

```
extensions.blender.org API      ─┐
awesome-blender catalog.json     ├─> catalog/build.py ─> catalog.json ─> shipped with the MCP server
GitHub GraphQL                   │                           ^
load test in headless Blender   ─┘                weekly GitHub Action
```

Layout inside blender-mcp. It can move to its own repository later.

```
catalog/
  sources/          raw snapshots from the three sources, never edited by hand
  curated/*.yaml    one file per entry you curate, so pull requests do not conflict
  schema.json
  build.py          merges everything into dist/catalog.json
  loadtest.py       runs inside Blender: install, enable, record errors
src/blender_mcp/catalog.py   search over catalog.json
```

A curated entry holds only what a person decides:

```yaml
id: magic_uv                 # the extension id on extensions.blender.org
name: Magic UV
kind: add-on                 # add-on, asset-source, standalone, or tutorial
repo: nutti/Magic-UV
category: texture-uv
summary: UV tools such as copy and paste, alignment, and packing.
alternatives: [texel_density_checker]
```

The build adds everything that can be looked up, and nobody types it by hand: Blender version range, SPDX license, permissions, stars, last push, last release, status, load-test result per Blender version, and the date of each check. For `magic_uv` today, the platform reports version 6.7.1, Blender 4.2 or later, GPL-2.0-or-later, and no special permissions.

Status rules:

| Status | When |
| --- | --- |
| archived | The repository is archived, or the extension left the platform |
| incompatible | The running Blender is at or above the extension's `blender_version_max`, which excludes that version, or the load test fails on it |
| stale | No push and no release in two years |
| quiet | No push in a year |
| active | Everything else |

Load test, as a weekly GitHub Action:

1. Download Blender 4.2 LTS and the current release from download.blender.org, and cache them.
2. For each extension, run `blender --background --factory-startup --command extension install-file -r user_default -e <zip>`, enable it, and record the first traceback if there is one.
3. Test the curated entries weekly and all 1,420 add-ons monthly, split across jobs.
4. Add-ons that need a GPU, a window, or a particular operating system will fail headless. Mark them *not testable headless*, not broken.

## New MCP tools

### Stage 1: the catalog, read-only

- `find_addons(query, category=None, include_incompatible=False)` ranks by text match, curation, and status. It filters by the running Blender's version, which `get_blender_status` already reports. Each result carries license, permissions, status, and where to install it from.
- `get_addon(id)` returns one entry in full.
- `list_installed_addons()` returns what this Blender has installed and enabled, and which have updates, from Blender's own preferences.

### Stage 2: installing, behind a switch

- `install_extension(id)` installs only from extensions.blender.org, through `bpy.ops.extensions.package_install(repo_index, pkg_id, enable_on_install=True)`. That operator exists in Blender 5.2.3.
  - Refuse when `bpy.app.online_access` is off, and tell the user where to turn it on. Never turn it on from the add-on. It is off in a factory setup.
  - Add an **Allow Installs** switch to the MCP panel, off every time Blender starts, like Allow Python. Installing an add-on runs someone else's code.
  - Return the declared permissions and license with the result.
  - Annotations: destructive and open-world.
  - Spike first. In the GUI the operator may run as a background job, so confirm that the add-on's timer can wait for it and report the result.
- `enable_addon`, `disable_addon`, and `uninstall_extension`.

### Stage 3: using add-ons without Python

- `list_addon_operators(addon_id)` lists the operators an add-on registers, with parameters read from Blender's RNA: type, default, range, and enum items.
- `run_addon_operator(operator, params, object=None)` checks `params` against RNA, then runs the operator the way `apply_transform` does today: `EXEC_DEFAULT` under a context override, as one undo step. It refuses modal operators, operators whose poll fails, and operators from add-ons that are not enabled.

This turns every add-on the user installs into tools, without writing a wrapper for each one.

### Stage 4: built-in tools that the list suggests

Many popular add-on features are things Blender core can already do. These need no install:

| Listed add-on | What people use it for | Tool in blender-mcp | When |
| --- | --- | --- | --- |
| Magic UV, Texel Density Checker | UV unwrapping, even texture scale | `unwrap_uv(name, method)`, and texel density in `get_object_info` | 0.4. Testing 0.3 showed that textures need UVs. |
| Sun Position | Sunlight from a place and a time | `set_sun(latitude, longitude, time)` | 0.4, with lights |
| 3D Print Toolbox | Non-manifold edges, thin walls | Checks in `check_scene` | 0.5, the scene doctor |
| Blender Assembly Skill | Overlapping and floating parts | `check_overlaps` in `check_scene` | 0.5 |
| NodeToPython | Node trees as code | `get_node_tree` and `edit_node_tree`, as JSON, for shader and Geometry Nodes | New. Geometry Nodes has 11 tutorials in the list, nearly as many as modeling (12). |
| Camera Shakify, Wiggle Bones | Camera shake, jiggle | Through `run_addon_operator`, or the 0.6 animation tools | 0.6 |
| OpenSKP, OGC 3D Tiles | More import formats | `import_file` | 0.7 |
| Sapling Tree Gen, Modular Tree, BagaPie | Trees and scattering | Install, then `run_addon_operator` | Stage 3 |

### Stage 5: more free assets from the list

| Source | License | How to connect | Note |
| --- | --- | --- | --- |
| ambientCG | CC0 | Public API, no key | Already planned for 0.7 |
| OpenHDRI | CC0 | Check whether it has an API | HDRIs up to 29K |
| Kenney | CC0 | Downloadable packs | Low-poly game assets |
| TheBaseMesh | CC0 | Check the terms | Real-world scale, already unwrapped |
| Poly Pizza | CC0 and Creative Commons | Check the API terms | Models under CC BY need credit shown |
| Smithsonian 3D | CC0 | Check the Open Access API | Photoscans |
| Patch Toolbox, Polyfork | Free | Both have their own MCP servers | Recommend using them alongside blender-mcp; do not wrap them |

Read each site's terms before automating downloads. ShareTextures, for example, forbids automated downloads in add-ons.

## What the other MCP servers in the list teach

| Project | What stands out | Take it? |
| --- | --- | --- |
| [MCP for Blender](https://github.com/ahujasid/mcp-for-blender) (37.6k stars, GPL-3.0) | The default choice. Free-form Python and asset integrations | Keep safety as the difference: tokens, Python off by default, typed tools with annotations. It is GPL-3.0, so do not copy its code into MIT-licensed blender-mcp. |
| [blender-mcp-bridge](https://github.com/seehiong/blender-mcp-bridge) (93 tools) | Records sessions and replays them | Yes. Each MCP edit is already a named undo step. Also log the commands, so a session can be replayed or exported as a script. |
| [bpy-dev/blender-mcp](https://github.com/bpy-dev/blender-mcp) | Looks up the Blender Python API at runtime | Yes, high value. `search_bpy_api(query)` reads RNA in the running Blender, so code for `execute_python` matches its version. |
| [Blender Agent Skills](https://github.com/EL4CTEO/blender-skills) (5k stars), [blender-kiln](https://github.com/elithril/blender-kiln), [Blender Agent Studio](https://github.com/ifBars/blender-agent-studio) | Workflows packaged as Agent Skills or Claude Code plugins | Yes. Ship a `skills/` folder of workflows built on our tools: product shot, game asset export, scene cleanup. |
| [dcc-mcp-blender](https://github.com/dcc-mcp/dcc-mcp-blender) | Typed tools across 3D apps | Already done: typed schemas and the schema test. |
| [BlenderWorld](https://github.com/QwenLM/BlenderWorld) (223 tasks), [BlenderGym](https://github.com/richard-guyunqi/BlenderGym-Open) (245 scenes), [Blender AI Arena](https://blenderai.org/) | Benchmarks for AI working in Blender | Yes. Run a subset with blender-mcp and publish the score. A claim of *better* convinces only with a number. |

## Plan

In order. Each stage ends with a check you can run.

1. **0.4 as planned, plus `unwrap_uv` and `search_bpy_api`.** Done when a Poly Haven texture on a user's mesh without UVs looks right after one more call, and a script written from `search_bpy_api` output runs on Blender 5.2.
2. **The catalog's data pipeline.** Done when `catalog.json` builds from the three sources, a weekly Action refreshes it, and the load test reports results for the curated entries on 4.2 LTS and 5.2.
3. **Read-only catalog tools.** Done when *"find me a free add-on for X that works in my Blender"* returns only compatible results, each with license and permissions.
4. **Installing, behind the switch.** Spike first. Done when install refuses with Online Access off, refuses with Allow Installs off, and otherwise installs and enables an extension. Test this in the isolated GUI setup, never in a real Blender configuration.
5. **The operator bridge.** Done when Sapling Tree Gen installs and the model makes a tree through `run_addon_operator`, as one undo step.
6. **Skills and the benchmark.** Done when `skills/` has three workflows and the README shows a benchmark score.
7. **A public site, optional.** The catalog can render a website and an `llms.txt` the way awesome-blender does. Do this last: it is where awesome-blender is already strongest.

Stages 2 and 3 could become 0.5 and move the scene doctor to 0.6, or come after it. That choice belongs in [ROADMAP.md](ROADMAP.md).

## Rules that keep it better

1. **Every fact has a source and a date**: the platform, GitHub, or our own load test. Nobody types compatibility by hand.
2. **Status is computed, not judged.**
3. **The user's switches win**: Online Access, Allow Python, and Allow Installs.
4. **Reuse and credit.** awesome-blender's data is CC0; still say where curation came from.
5. **Use APIs and respect terms.** Do not scrape sites that refuse automated access.
6. **Keep entries small**: one YAML file per curated entry, so pull requests do not conflict.

## How this audit was done

- **The list's data:** `web/public/catalog.json` and `web/src/data/github_meta.json` from the `master` branch, read on December 6, 2026.
- **GitHub:** GraphQL queries, 40 repositories at a time, for archive status, last push, stars, detected license, latest release, and a `blender_manifest.toml` or `__init__.py` at the repository root.
- **Blender's platform:** the extensions.blender.org API (`/api/v1/extensions/`, 1,731 entries). The list stores URL slugs such as `magic-uv`, while the API uses ids such as `magic_uv`, so entries were matched on the slug in each download URL. All 54 matched.
- **Links:** HEAD, then GET when HEAD failed, with a 15-second timeout, 12 at a time. YouTube videos and playlists were checked through oEmbed.
- **Blender 5.2.3:** checked that `bpy.ops.extensions.package_install` exists and that `bpy.app.online_access` is off in a factory setup.
- **Limits:**
  - Checking only the repository root misses add-ons kept in a subfolder.
  - A 403 is not a dead link.
  - *Stale* means no recent activity, not broken.

## Sources

- [agmmnn/awesome-blender](https://github.com/agmmnn/awesome-blender): README, CONTRIBUTING, `lychee.toml`, workflows `maintenance.yml` and `sync-catalog.yml`, and `web/src/data/schema.ts`
- [extensions.blender.org API](https://extensions.blender.org/api/v1/extensions/)
- [GitHub GraphQL API](https://docs.github.com/en/graphql)
- [YouTube oEmbed](https://www.youtube.com/oembed)
