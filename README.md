# Internal Terraform Module Factory

An AI-powered internal portal that ingests official open-source AWS Terraform modules from [`terraform-aws-modules`](https://github.com/terraform-aws-modules), automatically removes restricted resources (**IAM Roles/Policies**, **Security Groups**, and **VPC/Subnets**), parameterizes them as clean input variables, validates the result in a self-healing Terraform sandbox, generates a ready-to-copy `examples/simple/` folder, and opens a GitHub Pull Request.

---

## Table of Contents
1. [The Problem It Solves](#1-the-problem-it-solves)
2. [System Architecture Diagram](#2-system-architecture-diagram)
3. [End-to-End Flow Diagram](#3-end-to-end-flow-diagram)
4. [Tech Stack & Why We Chose Each Tool](#4-tech-stack--why-we-chose-each-tool)
5. [Generated Module Structure](#5-generated-module-structure)
6. [Quick Start (Local & EC2)](#6-quick-start-local--ec2)
7. [Demo & KT Talking Points](#7-demo--kt-talking-points)

---

## 1. The Problem It Solves

Official open-source modules from `terraform-aws-modules` try to create **everything** out of the box—including IAM roles, security groups, VPCs, and subnets. In most enterprises, this violates security and platform governance:

- **Before (Manual):** Platform engineers had to download an upstream module, hunt through hundreds of lines of HCL, delete forbidden resource blocks, convert internal references into variables, fix broken outputs, test `terraform validate`, write a consumer example, and manually open a PR.
- **After (Automated Factory):** Engineers pick a module from a dropdown, toggle the policy checkboxes, and click one button. An AI workflow handles ingestion, policy refactoring, validation with automatic error-fixing retries, example generation, and GitHub PR creation—while keeping humans in the loop via PR review.

---

## 2. System Architecture Diagram

```mermaid
flowchart LR
    User([Engineer / Browser UI]) -->|1. Picks module & policies| Container[EC2 Instance<br/>Docker Container]

    subgraph Container [Internal Terraform Module Factory]
        UI[Web UI<br/>HTML + Tailwind] <-->|Live SSE Progress| API[FastAPI Backend]
        API --> Agent[LangGraph AI Workflow]
        Agent <--> Scanner[python-hcl2<br/>Policy Scanner]
        Agent <--> Sandbox[Terraform CLI<br/>fmt / init / validate]
    end

    Agent -->|2. List & fetch latest release| Upstream[(GitHub<br/>terraform-aws-modules)]
    Agent <-->|3. Refactor HCL & fix errors| Gemini([Google Gemini API<br/>gemini-3.5-flash-lite])
    Agent -->|4. Create repo, branch & PR| Target[(Target GitHub Repo<br/>Hardened Module)]
    Secrets[(AWS Secrets Manager)] -.->|GITHUB_TOKEN & GEMINI_API_KEY| Container
```

---

## 3. End-to-End Flow Diagram

```mermaid
flowchart TD
    Start([Start: User clicks Generate]) --> Ingest[1. INGEST<br/>Download latest release tarball<br/>from terraform-aws-modules]
    Ingest --> Scan[2. SCAN<br/>python-hcl2 detects forbidden<br/>IAM / SG / VPC resources]
    Scan --> Check{Violations<br/>found?}

    Check -- No --> Validate
    Check -- Yes --> Refactor[3. REFACTOR<br/>Gemini strips bad resources,<br/>adds variables & builds examples/simple/]

    Refactor --> Validate[4. VALIDATE<br/>Run terraform fmt,<br/>init -backend=false & validate]

    Validate --> Pass{Validation<br/>passed?}
    Pass -- Yes --> Publish[5. PUBLISH<br/>Create feature branch, commit files<br/>& open GitHub PR]
    Pass -- "No (Retry < 3)" --> Fix[Feed exact Terraform stderr<br/>back to Gemini to self-heal]
    Fix --> Refactor
    Pass -- "No (3 retries used)" --> PublishWarn[5. PUBLISH with Warning<br/>Open PR + attach error details]

    Publish --> Done([Done: Show PR Link & tfvars preview])
    PublishWarn --> Done
```

---

## 4. Tech Stack & Why We Chose Each Tool

| Layer | Technology | What It Does | Why We Chose It |
| :--- | :--- | :--- | :--- |
| **Compute & Packaging** | **AWS EC2 (Free Tier) + Docker** | Runs the application in an isolated container. | Low-cost/Free-Tier friendly. Bundles Python and Terraform CLI together for consistent execution. |
| **Secrets** | **AWS Secrets Manager + IAM Role** | Securely stores `GITHUB_TOKEN` and `GEMINI_API_KEY`. | Keeps credentials out of Git and source code. |
| **Frontend UI** | **HTML + Tailwind CSS** | Clean web portal with dynamic module dropdown and live logs. | Zero build step—lightweight and served directly by FastAPI. |
| **Backend API** | **FastAPI + SSE** | Connects the UI to the agent and streams live progress. | Server-Sent Events (SSE) show each step (`[INGEST]`, `[SCAN]`, `[VALIDATE]`) in real time. |
| **Agent Orchestration** | **LangGraph** | Stateful workflow engine that manages the pipeline. | Enables deterministic retry loops (self-healing Terraform validation up to 3 attempts). |
| **LLM** | **Google Gemini (`gemini-3.5-flash-lite`)** | Refactors HCL2 files and fixes validation errors. | Fast, cost-effective, and supports structured JSON outputs matching our file schema. |
| **Static Analysis** | **`python-hcl2`** | Deterministically parses `.tf` files to find policy violations. | Ensures accurate detection before the LLM ever edits a file. |
| **Validation Sandbox** | **Terraform CLI** | Runs `fmt`, `init -backend=false`, and `validate`. | Verifies generated HCL actually compiles before opening a Pull Request. |
| **GitOps Automation** | **PyGithub** | Automates GitHub repo, branch, commit, and PR creation. | Keeps every change auditable and reviewable through standard Pull Requests. |

---

## 5. Generated Module Structure

Every generated Pull Request organizes the target repository into a standard, reusable layout:

```text
tf-internal-<module>/
├── data.tf                  # Data source blocks
├── locals.tf                # Local value expressions
├── main.tf                  # Hardened resource blocks (restricted resources stripped)
├── variables.tf             # Strongly-typed input variables (including newly parameterized ones)
├── outputs.tf               # Clean outputs (broken references removed)
├── versions.tf              # Terraform & AWS provider version constraints
├── terraform.tfvars.example # Sample inputs for quick reference
├── MIGRATION_NOTES.md       # Summary of removed resources and new variables
└── examples/
    └── simple/              # Ready-to-copy consumer example for infra repos
        ├── versions.tf
        ├── provider.tf
        ├── main.tf          # Calls the root module via source = "../.."
        ├── variables.tf
        ├── outputs.tf
        └── terraform.tfvars.example
```

---

## 6. Quick Start (Local & EC2)

### Prerequisites
- Docker installed
- A **GitHub Personal Access Token (PAT)** with `repo` scope (or fine-grained: **Administration**, **Contents**, and **Pull requests** Read/Write)
- A **Google Gemini API Key**

### 1. Create a `.env` file
```env
GITHUB_TOKEN=ghp_your_token_here
GEMINI_API_KEY=AIza_your_gemini_key_here
```

### 2. Build and Run the Container
```bash
docker build -t tf-module-factory .
docker run -d --restart unless-stopped --name tf-factory \
  -p 8000:8000 --env-file .env tf-module-factory
```

### 3. Open the Portal
- Local: `http://localhost:8000`
- EC2: `http://<YOUR_EC2_PUBLIC_IP>:8000` (ensure Security Group allows inbound TCP `8000` from your IP)

### Security Note
Always keep `.env` listed in `.gitignore` so secrets are never committed to GitHub.

---

## 7. Demo & KT Talking Points

1. **Problem (1 min):** Official AWS modules create IAM, SGs, and VPCs that our teams aren't allowed to manage in app code. Manual refactoring is slow and error-prone.
2. **Architecture (1 min):** Walk through the two Mermaid diagrams above—highlight **deterministic scanning (`python-hcl2`)** + **AI refactoring (Gemini)** + **self-healing validation (`terraform validate` loop)**.
3. **Live Demo (2–3 min):** Open the portal, show the dynamically loaded `terraform-aws-modules` dropdown, pick a module like `ec2-instance` or `rds`, run the pipeline, and narrate the live SSE logs.
4. **Result (1 min):** Open the generated GitHub PR to show `MIGRATION_NOTES.md`, the clean root `.tf` files, and the ready-to-copy `examples/simple/` folder.
5. **Governance (30 sec):** Remind the team that AI accelerates the work, while Pull Requests ensure humans always review and approve before merging.
