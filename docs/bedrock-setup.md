# Connecting Cognitive Mesh to Amazon Bedrock

There are two credentials, used for two different jobs:

| Credential | Who uses it | What for |
|---|---|---|
| **IAM access key** (`aws configure`) | You and the AWS CLI | Checking access, listing models, running the probe |
| **Bedrock API key** (`AWS_BEARER_TOKEN_BEDROCK`) | The app (`logic/`) | Every model call, through the OpenAI-compatible Mantle endpoint `https://bedrock-mantle.us-east-1.api.aws/v1` |

The app only needs the Bedrock API key. The access key is for diagnosing problems.

> **Error 002, cause found on 2026-12-10:** the account had never submitted the Bedrock **use-case form**. Check with `aws bedrock get-use-case-for-model-access --region us-east-1`. "You have not filled out the request form" means it's missing. The form gates every model, not just Anthropic. Submit it from the console as the account owner: Bedrock → Model catalog → open any Anthropic Claude model → **Submit use case details**. Wait about 15 minutes, then re-run Step 5.
>
> **If it still fails after the form:** the current error "Access to Bedrock models is not allowed for this account" (Error 002) is an account-level block. New keys will **not** fix it. First open a support case: Support → Create case → *Account and billing*. Mention Error 002, that the models show AUTHORIZED, and that calls worked on 2026-12-07. You can do the steps below in parallel, then test once AWS confirms the block is lifted.

---

## Step 1 — Create an IAM user for the CLI

Do this in the AWS console, signed in as the account owner (root) or an admin.

1. Set the region (top right) to **US East (N. Virginia) us-east-1**.
2. Go to **IAM → Users → Create user**.
   - Name: `cognitive-mesh-dev`
   - Leave **"Provide user access to the AWS Management Console"** unticked. This user is for the CLI only.
3. Permissions: **Attach policies directly** and tick these:
   - `AmazonBedrockLimitedAccess`: call and list Bedrock models.
   - `AmazonBedrockMarketplaceAccess`: needed once per model provider. Models from OpenAI, NVIDIA and Z.ai go through a Marketplace subscription the first time they're used.
4. Create the user, then open it → **Add permissions → Create inline policy → JSON** and paste the policy below. It explicitly allows the Mantle endpoint and bearer-token calls, so the user isn't left depending on whatever the managed policy covers this month.

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Sid": "BedrockRuntime",
         "Effect": "Allow",
         "Action": [
           "bedrock:InvokeModel",
           "bedrock:InvokeModelWithResponseStream",
           "bedrock:CallWithBearerToken",
           "bedrock:ListFoundationModels",
           "bedrock:GetFoundationModel",
           "bedrock:GetFoundationModelAvailability"
         ],
         "Resource": "*"
       },
       {
         "Sid": "BedrockMantleOpenAICompatible",
         "Effect": "Allow",
         "Action": "bedrock-mantle:*",
         "Resource": "*"
       }
     ]
   }
   ```
   Name it `cognitive-mesh-bedrock-invoke` and save.

5. **Optional:** add this only if you want this CLI user to generate long-term Bedrock API keys itself. Otherwise do Step 3 from the console as admin, which is simpler. Create a second inline policy:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Sid": "ManageBedrockApiKeys",
       "Effect": "Allow",
       "Action": [
         "iam:CreateUser",
         "iam:AttachUserPolicy",
         "iam:CreateServiceSpecificCredential",
         "iam:ListServiceSpecificCredentials",
         "iam:UpdateServiceSpecificCredential",
         "iam:DeleteServiceSpecificCredential"
       ],
       "Resource": "*"
     }]
   }
   ```

Don't use `AdministratorAccess` or `AmazonBedrockFullAccess` for this user. The app never needs them.

## Step 2 — Create the access key and configure the CLI

1. Go to **IAM → Users → `cognitive-mesh-dev` → Security credentials → Create access key**.
2. Use case: **Command Line Interface (CLI)**. Tick the confirmation and click **Next → Create access key**.
3. Copy the **Access key ID** and **Secret access key**. The secret is shown only once.
4. In PowerShell:
   ```powershell
   aws configure
   # AWS Access Key ID:     <paste>
   # AWS Secret Access Key: <paste>
   # Default region name:   us-east-1
   # Default output format: json
   ```
5. **Check** that the CLI works:
   ```powershell
   aws sts get-caller-identity
   aws bedrock list-foundation-models --region us-east-1 --by-provider openai --query "modelSummaries[].modelId"
   aws bedrock get-foundation-model-availability --model-identifier openai.gpt-oss-120b --region us-east-1
   ```
   - `get-caller-identity` should show `.../user/cognitive-mesh-dev`.
   - The availability check should say `AUTHORIZED` / `AVAILABLE`.

The access key never goes into `logic/.env`.

## Step 3 — Create the Bedrock API key (what the app uses)

1. Go to **Amazon Bedrock console** (region **us-east-1**) → left menu **API keys** → **Long-term API keys** → **Generate long-term API keys**.
2. Expiration: **30 days**. A short-term key lasts at most 12 hours and only works in its region, so it's not suitable for the app.
3. Permissions: keep the default **`AmazonBedrockLimitedAccess`**.
4. Click **Generate**, then copy the key (`ABSK...`). It's shown only once.
5. AWS creates a separate IAM user for this key (named like `BedrockAPIKey-xxxx`). Open **IAM → Users → that user → Add permissions → Attach policies** and attach the `cognitive-mesh-bedrock-invoke` policy from Step 1. That way the key is allowed to call the Mantle endpoint (`bedrock-mantle:CreateInference`, `bedrock-mantle:CallWithBearerToken`), not just `bedrock-runtime`.
   - To make the policy reusable, create it once under **IAM → Policies → Create policy** (same JSON) instead of as an inline policy. You can then attach it to both users.

## Step 4 — Put the key in `logic/.env`

```dotenv
LLM_PROVIDER=bedrock
LLM_FALLBACK=gemini
AWS_BEARER_TOKEN_BEDROCK=<paste the ABSK key, no quotes>
AWS_REGION=us-east-1
```

- You can remove `BEDROCK_MODEL`, `MAX_OUTPUT_TOKENS`, `CHAT_MODEL_DEV` and `CHAT_MODEL_DEV_FALLBACK`. The app uses per-role models instead, defaulting to the tested set: `openai.gpt-oss-120b`, `nvidia.nemotron-super-3-120b`, `nvidia.nemotron-nano-3-30b` and `zai.glm-4.7-flash`.
- Keep the `GOOGLE_API_KEY*` lines: they are the fallback.

## Step 5 — Test the key (costs a fraction of a cent)

From `D:\Cognitive\logic`:
```powershell
uv run python -c "import os; from dotenv import load_dotenv; from openai import OpenAI; load_dotenv(); c = OpenAI(base_url='https://bedrock-mantle.us-east-1.api.aws/v1', api_key=os.environ['AWS_BEARER_TOKEN_BEDROCK']); print(len(list(c.models.list())), 'models'); r = c.chat.completions.create(model='openai.gpt-oss-120b', messages=[{'role':'user','content':'Say OK'}], max_tokens=50, reasoning_effort='low'); print(r.choices[0].message.content)"
```

| Result | Meaning | Fix |
|---|---|---|
| A model count, then `OK` | Working | Start the app |
| `401 Invalid bearer token` | Key mistyped or expired | Generate a new key (Step 3) |
| `403` naming `bedrock-mantle:...` | The key's user lacks Mantle permission | Step 3.5 |
| `403 ... not allowed for this account` / Error 002 | Account block | Support case (see the top) |
| `404` for one model | Model not offered on this account | Use another role model |
| `429` on the very first call | Quota is 0 for that model | Request a quota increase in Service Quotas; don't retry |

## Housekeeping

- The long-term key expires after 30 days, and calls then return 401. Repeat Step 3 and update `.env`.
- Delete old keys: **Bedrock → API keys**, and **IAM → Users → Security credentials** for the access key.
- Never commit `logic/.env`, and never paste either key into chat or a ticket.
