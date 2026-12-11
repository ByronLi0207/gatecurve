# Would a faster image build speed up a Woodpecker CI pipeline?

Codeberg Pages serves static websites for projects hosted on Codeberg. Each push
to its `main` branch runs a Woodpecker CI pipeline that builds the server and a
multi-platform container image. A maintainer may ask how much a faster image
build would save, and what would hold the push up next.

This case uses pipeline 1095 of `Codeberg/pages-server` on the public Woodpecker
server at ci.codeberg.org. It ran on 2026-01-19 and was downloaded on 2026-12-11
from the public Woodpecker API without a login. The project is licensed under
EUPL-1.2. [Pipeline](https://ci.codeberg.org/repos/11239/pipeline/1095) and
[CI file at that commit](https://codeberg.org/Codeberg/pages-server/src/commit/9f6342a7dd646f80ef6eac520c19fd954f628684/.woodpecker/build.yml)

This push ran four steps. Woodpecker clones the repository first. The CI file
says `vendor` runs next, and `build` and `docker-next` both depend on `vendor`.
The other steps in the file run only for pull requests or tags.

## Prepare the input

[Install gatecurve](../README.md#install). In an empty folder, download the
pipeline and write a timing CSV. The `needs` column copies the `depends_on`
lines from the CI file. [Prepared CSV](../examples/pages-server-pipeline.csv)

```sh
curl -fsS -o pipeline.json "https://ci.codeberg.org/api/repos/11239/pipelines/1095"
jq -r '"id,duration_s,needs,target", (.workflows[0].children[] |
  [.name, (.finished - .started),
   (if .name == "clone" then "" elif .name == "vendor" then "clone" else "vendor" end),
   (.name == "docker-next")] | @csv)' pipeline.json > pages-server.csv
```

## Analyze the pipeline

```sh
gatecurve analyze pages-server.csv --output-dir out
```

```text
Modeled pipeline time: 1,345 s. Limited by: clone > vendor > docker-next
Open report: out/report.html

Target jobs: docker-next

Speedup of target jobs  Pipeline time  Then limited by
about 2.13x             1,105 s        clone > vendor > build
```

Woodpecker reports 1,371 seconds from pipeline start to finish, so 26 seconds
are spent outside the steps. The image build takes 452 seconds and the binary
build 212 seconds. Making the image build about 2.13 times faster (exactly
113/53 with `--details`) saves 240 seconds. After that the binary build sets
the finish time. The clone and `go mod vendor` steps take 893 seconds before
either build starts, so they are the larger target.

By hand: 443 + 450 + 452 = 1,345 s, 443 + 450 + 212 = 1,105 s, and 452 / 212 = 2.132.

This one pipeline cannot show whether the slow clone was a one-off on a busy
runner. It also cannot say how the times change for tags or pull requests,
which run other steps.
