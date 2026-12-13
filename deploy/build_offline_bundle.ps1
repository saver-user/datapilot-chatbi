<#
.SYNOPSIS
    构建 DataPilot 私有化离线交付包（适用于客户断网内网环境）。
.DESCRIPTION
    1. 构建 datapilot-backend 与 datapilot-frontend 镜像；
    2. 导出所有镜像（含 pgvector 与 redis）为单文件 tar 包；
    3. 复制 docker-compose.yml、.env.example、data/meta_schema.sql 与私有化运维手册至输出目录。
#>
param(
    [string]$Version = "1.0.0",
    [string]$OutputDir = "dist\datapilot-offline-bundle"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Target = Join-Path $Root $OutputDir

New-Item -ItemType Directory -Force -Path $Target | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Target "data") | Out-Null

Write-Host "[1/4] 构建 DataPilot 生产镜像 (v$Version)..." -ForegroundColor Cyan
docker build -f (Join-Path $Root "backend\Dockerfile") -t "datapilot-backend:$Version" $Root
docker build -f (Join-Path $Root "frontend\Dockerfile") --build-arg NEXT_PUBLIC_BACKEND_URL=http://localhost:8001 -t "datapilot-frontend:$Version" $Root

Write-Host "[2/4] 拉取基础依赖镜像..." -ForegroundColor Cyan
docker pull pgvector/pgvector:pg16
docker pull redis:7-alpine

Write-Host "[3/4] 导出离线镜像包 images.tar..." -ForegroundColor Cyan
docker save -o (Join-Path $Target "images.tar") `
    "datapilot-backend:$Version" `
    "datapilot-frontend:$Version" `
    "pgvector/pgvector:pg16" `
    "redis:7-alpine"

Write-Host "[4/4] 复制部署清单与初始化脚本..." -ForegroundColor Cyan
Copy-Item (Join-Path $Root "docker-compose.yml") $Target
Copy-Item (Join-Path $Root ".env.example") (Join-Path $Target ".env.prod.example")
Copy-Item (Join-Path $Root "data\meta_schema.sql") (Join-Path $Target "data\")
Copy-Item (Join-Path $Root "docs\private-deployment.md") $Target

Write-Host "离线交付包已生成：$Target" -ForegroundColor Green
Write-Host "客户内网加载命令：docker load -i images.tar && docker compose up -d" -ForegroundColor Yellow
