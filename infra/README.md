# Test evidence in AWS S3: setup

Every Jenkins build's results (Robot reports and logs, the Xray Test Execution it created, a manifest with a
SHA-256 hash of every file) are kept in an S3 bucket for 180 days, as one zip per build. This page sets up the AWS side, once, by
hand in the AWS console: the bucket, its rules, and a limited identity for Jenkins. Nothing here changes the
lab's code or Jenkins pipelines; that comes after these steps are done and checked.

Everything is described in one CloudFormation template, [`evidence-bucket.yaml`](evidence-bucket.yaml), so
nothing is missed, the setup is reviewable, and it can be removed in one go ([Teardown](#teardown)).

| Step | What | Time |
|---|---|---|
| [1](#1-check-the-region) | Check the region | 2 min |
| [2](#2-create-the-bucket-and-the-jenkins-user) | Create the bucket and the Jenkins user from the template | 5 min |
| [3](#3-create-the-jenkins-access-key) | Create the Jenkins access key | 3 min |
| [4](#4-add-the-key-and-the-bucket-to-jenkins) | Add the key and the bucket to Jenkins | 5 min |
| [5](#5-check-everything) | Check everything | 5 min |

## What gets created, and why

**The bucket**, `gkes-lab-evidence-<account id>` (bucket names are unique across all of AWS; the account id
makes this one unique):

| Setting | Value | Why |
|---|---|---|
| Region | Europe (London) eu-west-2 | close by; the data stays in the UK |
| Block all public access | on | evidence is never reachable from the internet |
| Object ownership | bucket owner enforced | access is decided by policies only, not per-file permissions |
| Encryption at rest | S3-managed keys (SSE-S3) | free, nothing to manage |
| Versioning | on | an overwritten file keeps its previous version: evidence cannot be silently replaced |
| Lifecycle: `expire-evidence` | files under `evidence/` deleted after 180 days; previous versions after 30 days | the retention; keeps the cost near zero with no manual clean-up |
| Lifecycle: `remove-expired-delete-markers` | removes the markers left once old versions are gone | housekeeping |
| Lifecycle: `expire-ml` (and its delete-marker rule) | files under `ml/` deleted after 730 days; previous versions after 30 days | stage 3's datasets, model cards and insights outlive the evidence they came from, so models can learn from two years of builds |
| Bucket policy: `DenyInsecureTransport` | anything not sent over HTTPS is refused | encrypted in transit too |
| Object Lock | off | Object Lock could not be turned off again, and would stop the teardown; the no-delete permission below is enough for a demo |

**The Jenkins user**, `lab-jenkins-evidence`: no console password, only an access key, and one policy,
`evidence-add-read-list`:

| Allowed | Only on |
|---|---|
| add files (`s3:PutObject`), read them (`s3:GetObject`, `s3:GetObjectAttributes` for checksums) | `evidence/*` in this bucket |
| add and read ML data (`s3:PutObject`, `s3:GetObject`) | `ml/*` in this bucket (stage 3) |
| list files (`s3:ListBucket`) | the `evidence/` and `ml/` folders of this bucket |
| **denied, always:** delete files or versions, change the lifecycle, versioning or bucket policy, delete the bucket | this bucket |

So a leaked key cannot delete or replace evidence (an overwrite keeps the previous version), cannot touch any
other bucket or service, and cannot change the account.

**Not in the template:** the access key itself. If CloudFormation made it, the secret would show in the stack's
details; you create it by hand in step 3 and it goes straight into Jenkins.

**Cost:** a lab-all build is about 15 MB of evidence; at around 30 builds a month that is under 0.5 GB, a few
cents a month. On the Free plan it is covered by the credits.

## 1. Check the region

1. Sign in to the AWS console and type **CloudFormation** in the search bar at the top; open it.
2. The region menu is at the top right, next to your account name. Choose **Europe (London) eu-west-2**.

If London is not in the list (the Free plan may offer fewer regions), stop and tell Claude which regions are
listed: the template works in any region, but Jenkins needs to know which one.

## 2. Create the bucket and the Jenkins user

In CloudFormation, with London selected:

1. **Create stack** → **With new resources (standard)**.
2. **Choose an existing template** → **Upload a template file** → **Choose file** → select
   `infra\evidence-bucket.yaml` from this repository → **Next**.
3. **Stack name:** `gkes-lab-evidence`. **Parameters:** keep the defaults (`RetentionDays` 180,
   `MlRetentionDays` 730, `OldVersionDays` 30) → **Next**.
4. **Configure stack options:** change nothing → **Next**.
5. **Review:** at the bottom, tick **"I acknowledge that AWS CloudFormation might create IAM resources with
   custom names"** (the template names its user `lab-jenkins-evidence`) → **Submit**.
6. Wait about a minute, pressing the refresh button, until the stack's status is **CREATE_COMPLETE**.
7. Open the **Outputs** tab. Keep it open: step 4 needs `BucketName` and `Region`.

**If the status becomes `ROLLBACK_COMPLETE` or `CREATE_FAILED`:** open the **Events** tab and find the first
line marked failed; its **Status reason** says why. Tell Claude that reason (it contains no secrets). Then delete
the failed stack (**Delete**) before trying again.

## 3. Create the Jenkins access key

This is the step the Free plan might not allow (it limits some IAM features). If it is refused, stop and tell
Claude the message: there are other ways, to be discussed before choosing one.

1. Type **IAM** in the search bar; open it → **Users** → **lab-jenkins-evidence**.
2. Tab **Security credentials** → **Access keys** → **Create access key**.
3. Use case: **Application running outside AWS** (if not offered: **Other**) → **Next**.
4. Description tag: `jenkins` → **Create access key**.
5. The page shows the **Access key ID** and the **Secret access key**, the secret only this once. Keep the page
   open and go straight to step 4.

The secret goes **only into Jenkins**: not into this repository, a file, an email, or a chat with Claude. Do not
use **Download .csv file**, so no copy is left on the disk. If the page closes before the secret is in Jenkins,
no harm done: deactivate and delete that key, and create a new one.

## 4. Add the key and the bucket to Jenkins

**The key** (Jenkins, http://127.0.0.1:8090):

1. Manage Jenkins → **Credentials** → **System** → **Global credentials (unrestricted)** → **Add credentials**.
2. Kind: **Username with password**.
3. Username: the **Access key ID**. Password: the **Secret access key**.
4. ID: `aws-evidence`. Description: `AWS S3 evidence upload (lab-jenkins-evidence)`.
5. **Create**. Now close the AWS page that showed the secret.

**The bucket name and region**, as Jenkins settings rather than in the pipeline code: the repository is public
and the bucket name contains the account id.

1. Manage Jenkins → **System** → **Global properties** → tick **Environment variables** → **Add**:
   - Name `EVIDENCE_BUCKET`, Value: `BucketName` from the stack's Outputs tab.
   - **Add** again: Name `EVIDENCE_REGION`, Value: `Region` from the Outputs tab (`eu-west-2`).
2. **Save**.

## 5. Check everything

In the AWS console (S3 → the bucket → each tab):

- [ ] **Permissions:** Block public access: **On** (all four). Object Ownership: **Bucket owner enforced**.
  Bucket policy: one statement, `DenyInsecureTransport`.
- [ ] **Properties:** Bucket Versioning: **Enabled**. Default encryption: **SSE-S3**. Object Lock: **Disabled**.
- [ ] **Management:** two lifecycle rules, `expire-evidence` and `remove-expired-delete-markers`, both Enabled.

In IAM → Users → `lab-jenkins-evidence`:

- [ ] **Permissions:** exactly one policy, `evidence-add-read-list`.
- [ ] **Security credentials:** Console access **Disabled**; one access key, **Active**.

In Jenkins:

- [ ] Credential `aws-evidence` exists (Manage Jenkins → Credentials).
- [ ] `EVIDENCE_BUCKET` and `EVIDENCE_REGION` are set (Manage Jenkins → System → Global properties).

Then tell Claude the setup is done. The key's real test comes with the Jenkins changes: the first build uploads
its evidence, and checks that deleting is refused.

## What Jenkins uploads

After publishing to Xray, every `lab-*` build uploads its evidence (the **Publish evidence** stage), whether the
tests passed or failed. `lab-healthcheck` uploads only when a service is unhealthy. The code is `evidence/`.

One zip per build, so the evidence is one download:

```
evidence/<job>/<yyyy>/<mm>/<dd>/<build>-<commit>/      e.g. evidence/lab-all/2026/12/25/15-11ce2fe/
    evidence-<job>-<build>-<commit>.zip                e.g. evidence-lab-all-15-11ce2fe.zip, holding:
        all/output.xml, all/log.html, all/report.html  the Robot results (one suite's folder in a suite job)
        all/xray-result.json                           the Xray Test Execution, Test Plan and Test Set keys
        all/telemetry.json                             the results as data: tests, waits, build (see below)
        healthcheck.json                               the health status (lab-healthcheck)
        manifest.json                                  build, commit, results, every file's size and SHA-256
```

- **Before uploading**, every file is searched for the lab's secrets (the lab secrets file, and the Xray, Jira
  and AWS secrets of the build). One found: nothing is uploaded and the build says which file and which secret
  (never its value).
- **The zip is sent in one request with its SHA-256 checksum**: S3 checks it on arrival and refuses a damaged
  zip, and one object arrives whole or not at all. The build log ends the stage with the zip's SHA-256 ("Evidence
  zip SHA-256: ..."), also kept in `evidence-result.json`. The same files always make exactly the same zip.
- Builds from before 26 December 2026 uploaded the files one by one, with `manifest.json` next to them.
- **Telemetry:** `telemetry.json` holds the build's results as data, for observability and machine learning:
  every test (Xray key, status, duration, failure message), every wait for the pipeline (for example Kafka to
  Elasticsearch: how long it took to deliver), and the build's totals and time per suite. It is built from
  `output.xml` just before the upload (`telemetry/`) and checked against its contract; if it cannot be made, the
  build warns and the evidence is uploaded without it. Design: `docs/design/stage-1-build-telemetry.md`.
  `.\run.ps1 telemetry <zip or folder of zips>` summarises downloaded evidence; zips from before telemetry are
  read from their `output.xml`.
- **After uploading, a delete is attempted and must be refused**: proof, in every build, that the Jenkins key
  cannot remove evidence. The log says "Delete check: refused, as it must be".
- **The links:** the build's description ends with "Evidence in S3: <folder>", and the Xray Test Execution's
  description has a line "Evidence in S3 (kept 180 days): <folder>". The bucket name is not shown there (it
  contains the account id): it is the `EVIDENCE_BUCKET` setting.
- **If S3 cannot be reached**, or the upload fails, the build becomes UNSTABLE with the reason in the log; the
  tests' results and the Xray publish are not affected. The `UPLOAD_EVIDENCE` parameter (default on) turns the
  upload off for a build.

Locally, `.\run.ps1 evidence-preview <suite|all>` shows what would be uploaded, with each file's hash, and
writes the zip as it would be uploaded to `results\<suite>\evidence-preview.zip`; nothing leaves the PC (an
upload outside Jenkins is refused).

## Finding and checking evidence

1. S3 → the bucket → `evidence/` → the job → date → `<build>-<commit>` (the folder in the build's description).
2. Select the zip (`evidence-<job>-<build>-<commit>.zip`) → **Download**. That is all the build's evidence;
   unzip it to read the Robot report and log.
3. Optional, to show it is exactly what the build uploaded (for example in an audit):
   ```powershell
   .\run.ps1 evidence-verify C:\Users\<you>\Downloads\evidence-lab-all-15-11ce2fe.zip
   ```
   It prints the zip's SHA-256 (compare it with the one in the build log) and lists each file as **OK** (its
   SHA-256 matches the manifest), **CHANGED**, **EXTRA** (in the zip but not in the manifest) or missing.
   For a build from before the zip, download `manifest.json` and the files into one folder and give the folder.

## Looking after it

- **Retention** is automatic: S3 deletes each file 180 days after its upload, and previous versions 30 days
  after they were replaced. To change it, update the stack (CloudFormation → the stack → **Update** → **Use
  existing template**) with other `RetentionDays` / `MlRetentionDays` / `OldVersionDays`.
- **After a change to the template** (e.g. stage 3 added the `ml/` area): CloudFormation → `gkes-lab-evidence`
  → **Update** → **Replace existing template** → **Upload a template file** → `infra\evidence-bucket.yaml` →
  **Next** → keep the parameters → **Next** → **Next** → tick the IAM acknowledgement → read the change set
  (for stage 3: the bucket and the user are *Modify*, never *Replace*) → **Submit**. The access key and the
  evidence stay as they are.
- **Rotate the access key every 90 days:** IAM → the user → Security credentials → **Create access key** (a user
  may have two) → update the `aws-evidence` credential in Jenkins with the new pair → run a build → back in
  IAM, **Deactivate** the old key, then **Delete** it.
- **If the key may have leaked:** deactivate it in IAM at once, then rotate as above. It could only add and read
  evidence, never delete it.

## Teardown

When the lab is finished, about 10 minutes:

1. **Keep what you want (optional):** S3 → the bucket → `evidence/` (and `ml/`) → select → **Download**.
2. **Empty the bucket:** S3 → select the bucket → **Empty** → type `permanently delete` → **Empty**. This also
   removes the previous versions. (A bucket must be empty before it can be deleted.)
3. **Delete the stack:** CloudFormation → `gkes-lab-evidence` → **Delete**. This removes the bucket, the Jenkins
   user and its access key in one go. If it fails with "The bucket you tried to delete is not empty", a build
   uploaded something after step 2: empty it again and delete the stack again.
4. **Jenkins:** delete the `aws-evidence` credential and the `EVIDENCE_BUCKET` / `EVIDENCE_REGION` settings.

**Closing the AWS account** (after the teardown, so nothing is left in it): console → your account name (top
right) → **Account** → **Close account**, at the bottom of the page. AWS keeps a closed account for 90 days, in
which it can be reopened; after that it is closed for good and anything left in it is deleted. A Free plan
account also closes by itself at the end of the plan (6 months, or when the credits are used up) unless it is
upgraded.
