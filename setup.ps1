# Windows version of setup.sh (PowerShell 5.1 or 7). Run it from the repo folder:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
# 1. creates the key pair that encrypts results (private half stays on this PC)
# 2. sets the ARTIFACT_PASSPHRASE secret (only if it does not exist yet)
# 3. asks for your Claude token (subscription) or API key and stores it as a secret (only if none exists)
# 4. commits and pushes the public key (only that file, only to the default branch)
# Same safety rules as setup.sh: nothing is written before the repo is confirmed and every read has
# succeeded; a failed read of the secrets stops the script; an existing secret or private key is never
# replaced; a repo that already publishes a results key we hold no private half of is never overwritten;
# the private key stays in your profile folder (owner-only), never in the repo; secrets only travel
# through hidden prompts and stdin.
$ErrorActionPreference = "Continue"
$TemplateRepo = "pierridotite/mobile-agent-testers"
$TemplateKeySha = "3852fd09efc2d4fca26e8154e0595b241b82b850ddcc78bbee2961b03fb3a551"
function Fail([string]$m) { Write-Host "ERROR: $m" -ForegroundColor Red; exit 1 }
function Sha256Text([string]$t) {
  $sha = [Security.Cryptography.SHA256]::Create()
  ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($t))) -replace "-", "").ToLower()
}
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { Fail "Install the GitHub CLI: winget install --id GitHub.cli" }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "Install Git: winget install --id Git.Git" }
gh auth status *> $null; if ($LASTEXITCODE -ne 0) { Fail "Run: gh auth login" }

# openssl ships with Git for Windows
$openssl = (Get-Command openssl -ErrorAction SilentlyContinue).Source
if (-not $openssl) {
  $gitDir = Split-Path (Split-Path (Get-Command git).Source)
  $openssl = @("$gitDir\usr\bin\openssl.exe", "$env:ProgramFiles\Git\usr\bin\openssl.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $openssl) { Fail "openssl not found: install Git for Windows (winget install --id Git.Git)" }

# ---- 1. which repository? gh and origin must agree, never the upstream template ---------------
git rev-parse --is-inside-work-tree *> $null; if ($LASTEXITCODE -ne 0) { Fail "Run this from inside your clone of the testers repo" }
Set-Location (git rev-parse --show-toplevel)
$root = (Get-Location).Path
$repo = gh repo view --json nameWithOwner -q .nameWithOwner
if ($LASTEXITCODE -ne 0 -or -not $repo) { Fail "gh cannot resolve this repository" }
$originUrl = git config --get remote.origin.url
if (-not $originUrl) { Fail "this clone has no 'origin' remote" }
$originRepo = ($originUrl -replace '^(https?://[^/]+/|git@[^:]+:|ssh://git@[^/]+/)', '') -replace '\.git$', ''
if ($repo -ine $originRepo) { Fail "gh targets '$repo' but origin is '$originRepo'. Run 'gh repo set-default $originRepo' and retry." }
if ($repo -ieq $TemplateRepo) { Fail "this is the upstream template ($TemplateRepo), not your own repo. Create yours with 'Use this template' and clone it." }
$branch = git symbolic-ref --short HEAD 2>$null
if (-not $branch) { Fail "detached HEAD: check out your default branch" }
$defaultBranch = gh repo view --json defaultBranchRef -q .defaultBranchRef.name
if ($LASTEXITCODE -ne 0 -or -not $defaultBranch) { Fail "cannot read the default branch" }
if ($branch -ne $defaultBranch) { Fail "you are on '$branch', but the default branch is '$defaultBranch'. Switch to it: the workflows run from there." }
git diff --cached --quiet; if ($LASTEXITCODE -ne 0) { Fail "files are already staged in this clone. Commit or unstage them first (git restore --staged .)." }
$up = git rev-parse --abbrev-ref --symbolic-full-name "@{u}" 2>$null
if ($up -ne "origin/$branch") { Fail "'$branch' must track 'origin/$branch' (it tracks '$up')" }
if ((git rev-list --count "@{u}..HEAD") -ne "0") { Fail "this clone has commits that are not pushed yet; the push at the end would publish them. Push or reset them first." }

# ---- 2. read everything before any write (fail closed) -----------------------------------------
$listOut = gh secret list -R $repo -L 1000 --json name -q ".[].name" 2>&1
if ($LASTEXITCODE -ne 0) { Fail "could not read the existing secrets of $repo. Nothing was changed. Needs repo admin access: check 'gh auth status' and retry." }
$secrets = @($listOut | ForEach-Object { "$_".Trim() })
$keyDir = Join-Path $HOME ".mobile-agent-testers"
$priv = Join-Path $keyDir (($repo -replace "/", "_") + ".pem")
if ($priv.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { Fail "the private key path ($priv) is inside the repo: refusing" }
$committedSha = ""
git cat-file -e HEAD:results_public.pem 2>$null
if ($LASTEXITCODE -eq 0) { $committedSha = Sha256Text (((git show HEAD:results_public.pem) -join "`n") + "`n") }

# ---- 3. plan and explicit confirmation of the target -------------------------------------------
Write-Host "Setting up agent testers for $repo (branch $branch)"
if ((gh repo view -R $repo --json visibility -q .visibility) -eq "PRIVATE") {
  Write-Host "Note: $repo is private. GitHub's runners are only free for public repos: here each macOS minute counts ten times against your Actions minutes."
}
$hasPass = $secrets -contains "ARTIFACT_PASSPHRASE"
$hasClaude = ($secrets -contains "CLAUDE_CODE_OAUTH_TOKEN") -or ($secrets -contains "ANTHROPIC_API_KEY")
Write-Host "Plan (secret names only, values are never shown):"
Write-Host ("  private key        : " + $(if (Test-Path $priv) { "exists, kept ($priv)" } else { "will be created ($priv)" }))
Write-Host ("  ARTIFACT_PASSPHRASE: " + $(if ($hasPass) { "exists, kept" } else { "will be set" }))
Write-Host ("  Claude credential  : " + $(if ($hasClaude) { "exists, kept" } else { "will be asked and set" }))
if ($env:CONFIRM_REPO -ne $repo) {
  $ans = Read-Host "Type the repository name ($repo) to continue"
  if ($ans -ne $repo) { Fail "repository not confirmed: nothing was changed" }
}

# ---- 4. the key pair: never replace, never orphan existing results -----------------------------
New-Item -ItemType Directory -Force -Path $keyDir | Out-Null
icacls $keyDir /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" *> $null   # owner only
if ($LASTEXITCODE -ne 0) { Fail "could not restrict $keyDir to your account (icacls failed): not creating a private key in a folder others may read" }
$newKey = $false
if (Test-Path $priv) {
  & $openssl pkey -in $priv -noout 2>$null
  if ($LASTEXITCODE -ne 0) { Fail "$priv exists but is not a readable private key: not replacing it. Restore your backup." }
} else {
  if ($committedSha -and $committedSha -ne $TemplateKeySha -and $env:ROTATE_KEY -ne "I-UNDERSTAND-OLD-RESULTS-WILL-BE-LOST") {
    Fail "$repo already publishes its own results key, but this PC has no private key for it ($priv). A new key would make every earlier encrypted result impossible to decrypt. Restore the private key to that path. To rotate on purpose: set ROTATE_KEY=I-UNDERSTAND-OLD-RESULTS-WILL-BE-LOST and run again."
  }
  $newTmp = Join-Path $keyDir (".new." + [Guid]::NewGuid().ToString("N"))
  & $openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out $newTmp
  if ($LASTEXITCODE -ne 0 -or -not (Test-Path $newTmp)) { Remove-Item $newTmp -ErrorAction SilentlyContinue; Fail "key generation failed" }
  icacls $newTmp /inheritance:r /grant:r "$($env:USERNAME):F" *> $null
  if ($LASTEXITCODE -ne 0) { Remove-Item $newTmp -ErrorAction SilentlyContinue; Fail "could not restrict the new private key to your account (icacls failed): removed the temporary key, nothing was published" }
  if (Test-Path $priv) { Remove-Item $newTmp; Fail "$priv appeared meanwhile: not replacing it" }
  Move-Item $newTmp $priv
  $newKey = $true
  Write-Host "Private key created: $priv (owner-only). It never leaves this PC and is never committed."
}
$pubText = ((& $openssl pkey -in $priv -pubout) -join "`n") + "`n"
if ($LASTEXITCODE -ne 0 -or $pubText -notmatch "BEGIN PUBLIC KEY" -or $pubText -match "PRIVATE") { Fail "cannot derive the public key" }
$pubSha = Sha256Text $pubText
# prove the pair works the way scripts/collect.sh uses it (RSA-OAEP) before anything is published
$tmpA = [IO.Path]::GetTempFileName(); $tmpB = [IO.Path]::GetTempFileName(); $tmpC = [IO.Path]::GetTempFileName(); $tmpD = [IO.Path]::GetTempFileName()
try {
  [IO.File]::WriteAllText($tmpA, $pubText)
  $check = [Guid]::NewGuid().ToString("N")
  [IO.File]::WriteAllText($tmpB, $check)
  & $openssl pkeyutl -encrypt -pubin -inkey $tmpA -pkeyopt rsa_padding_mode:oaep -in $tmpB -out $tmpC 2>$null
  $ok = ($LASTEXITCODE -eq 0)
  if ($ok) { & $openssl pkeyutl -decrypt -inkey $priv -pkeyopt rsa_padding_mode:oaep -in $tmpC -out $tmpD 2>$null; $ok = ($LASTEXITCODE -eq 0) -and ([IO.File]::ReadAllText($tmpD) -ceq $check) }
} finally { Remove-Item $tmpA, $tmpB, $tmpC, $tmpD -ErrorAction SilentlyContinue }
if (-not $ok) { Fail "the key pair failed an encrypt/decrypt self-test: not publishing anything" }
if ($committedSha -and $committedSha -ne $TemplateKeySha -and $committedSha -ne $pubSha) {
  Fail "the public key in the repo does not match your private key ($priv): not overwriting it. Restore the right private key, or rotate on purpose with ROTATE_KEY=I-UNDERSTAND-OLD-RESULTS-WILL-BE-LOST."
}
if ($newKey) {
  Write-Host "Fingerprint of the new public key: $pubSha"
  Write-Host "Back the private key up NOW (password manager or encrypted drive). Without it, results cannot be decrypted."
  $ans = Read-Host "Type 'yes' once the private key is backed up"
  if ($ans -ne "yes") { Fail "backup not confirmed. The key stays at $priv; run this script again after backing it up (nothing was published)." }
}

# ---- 5. secrets: set only what is absent, always bound to the confirmed repo ------------------
if ($hasPass) { Write-Host "Secret ARTIFACT_PASSPHRASE already exists: kept" }
else {
  $bytes = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $passphrase = ($bytes | ForEach-Object { $_.ToString("x2") }) -join ""
  $passphrase | gh secret set ARTIFACT_PASSPHRASE -R $repo
  if ($LASTEXITCODE -ne 0) { Fail "could not set ARTIFACT_PASSPHRASE" }
  Remove-Variable passphrase
  Write-Host "Secret ARTIFACT_PASSPHRASE set"
}
if ($hasClaude) { Write-Host "A Claude credential already exists: kept" }
else {
  Write-Host ""
  Write-Host "Claude access. Either:"
  Write-Host "  1) a Claude Pro/Max subscription: run 'claude setup-token' in another terminal and paste the token"
  Write-Host "  2) an Anthropic API key (pay per token)"
  do { $choice = Read-Host "Choose 1 or 2" } while (($choice -ne "1") -and ($choice -ne "2"))
  $name = if ($choice -eq "2") { "ANTHROPIC_API_KEY" } else { "CLAUDE_CODE_OAUTH_TOKEN" }
  $prefix = if ($choice -eq "2") { "sk-ant-api" } else { "sk-ant-oat" }
  $plain = $null
  for ($try = 1; $try -le 3 -and -not $plain; $try++) {
    $secure = Read-Host "Paste it (hidden)" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $candidate = ([Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)) -replace "\s", "" }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if (-not $candidate) { Write-Host "Nothing pasted, try again."; continue }
    if ($candidate -notmatch ("^" + [regex]::Escape($prefix) + "[0-9A-Za-z_-]{20,}$")) { Write-Host "That does not look like the expected credential ($prefix... letters, digits, - or _ only). Not saved."; continue }
    if ($choice -eq "2") {
      $code = 0
      try { Invoke-WebRequest -Uri "https://api.anthropic.com/v1/models" -Headers @{ "x-api-key" = $candidate; "anthropic-version" = "2023-06-01" } -UseBasicParsing -TimeoutSec 15 | Out-Null; $code = 200 }
      catch { if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode } }
      if ($code -ne 200) { Write-Host "Anthropic did not accept this key (HTTP $code): not saved."; continue }
      Write-Host "Key checked with Anthropic."
    } else { Write-Host "Note: a subscription token cannot be checked for free; a wrong one shows up as an error in the first run." }
    $plain = $candidate
  }
  if (-not $plain) { Fail "no valid credential after 3 tries: nothing was saved" }
  $plain | gh secret set $name -R $repo
  if ($LASTEXITCODE -ne 0) { Fail "could not set $name" }
  Remove-Variable plain, candidate
  Write-Host "Secret $name set"
}

# ---- 6. publish the public key: that one file, to the default branch, after a last confirmation
if ((-not $committedSha) -or $committedSha -eq $TemplateKeySha) {
  git diff --cached --quiet; if ($LASTEXITCODE -ne 0) { Fail "files got staged meanwhile: aborting before the commit" }
  $ans = Read-Host "Commit ONLY results_public.pem and push it to origin/${branch}? Type 'yes'"
  if ($ans -ne "yes") { Fail "not committed. Your secrets are set; run this script again to publish the key." }
  [IO.File]::WriteAllText((Join-Path $root "results_public.pem"), $pubText)
  git add -- results_public.pem
  git commit -q -m "Add results public key" -- results_public.pem
  if ($LASTEXITCODE -ne 0) { Fail "commit failed" }
  git push -q origin "HEAD:refs/heads/$branch"
  if ($LASTEXITCODE -ne 0) { Fail "push failed. The commit is local only: fix access and run 'git push origin $branch'." }
  Write-Host "Public key committed and pushed"
} else { Write-Host "The repo already publishes the matching public key: nothing to commit" }
Write-Host ""
Write-Host "Done. Run the demo (2 Android + 2 iOS testers on the demo app, about 20 min):"
Write-Host "  gh workflow run agent-testers.yml"
Write-Host "Follow it:"
Write-Host "  gh run watch"
