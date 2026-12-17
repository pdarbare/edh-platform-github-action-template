# arming the quality gate

`validate.py` runs on every build of every repository that uses `databricksBuildPipeline`. by
default it REPORTS and it does not decide. this page says how to make it decide, and what you
accept when you do.

## the 2 states

| state | what the build prints | what the build does |
|---|---|---|
| not armed | `Quality gate NOT ARMED - N issue(s) at severity HIGH or above` | nothing. the build passes |
| armed | `Quality gate PASSED` or `Quality gate FAILED - N net-new issue(s)` | a net-new issue fails the build |

a repository is armed when `jobConfigs.json` sets `Shared.quality_ratchet_file` and the file it
names is committed.

## how to arm

3 steps, in this order. do not skip step 2.

1. freeze the baseline. run the validator with `--freeze-grandfather-file` and let it write the
   counts for every file and rule pair that fails today.

   ```
   python resources/quality/validate.py --input-dir . \
       --freeze-grandfather-file quality-ratchet.json
   ```

2. READ THE DIFF. the file you just wrote is a promise. every count in it is debt this repository
   now carries on purpose, and no build will complain about it again. if the number surprises you,
   fix the code first and freeze afterwards.

3. commit the file, then name it in `jobConfigs.json`.

   ```json
   { "Shared": { "quality_ratchet_file": "quality-ratchet.json" } }
   ```

the next build fails only on a count ABOVE the frozen number. inherited debt does not block
anyone on day 1, and a new instance of the same defect stops the build.

## the warning that has to come before the step

**freezing the baseline IS the arming action.** it looks like a read, and it is not. after you
commit the frozen file and name it, this repository can fail a build for the first time.

2 consequences follow.

- the freeze must run on a clean tree. a run that freezes its own baseline can never fail, so
  `--grandfather-file` and `--freeze-grandfather-file` are mutually exclusive and the validator
  rejects a run that passes both.
- the freeze must run with the same linter and the same configuration that later builds will use.
  the frozen file stamps the sqlfluff version, the configuration hash and the allowed rules. a
  later run under a different envelope is not compared in silence, it says so.

## how to ratchet the debt down

re-freeze. when a count improves, the build prints
`improved <file>::<rule> <was> -> <now>. Rerun --freeze-grandfather-file to ratchet it down.`
re-freezing writes the lower number, and that number becomes the new ceiling.

do this on a schedule that a person owns. a baseline that is never re-frozen is a debt register
that only grows.

## who owns this

owner - harsh kumar. last verified 2026-08-07.

related - `resources/quality/qa/README.md` for the C2 and C3 config gate, which is a separate
gate with its own declaration and its own baseline.
