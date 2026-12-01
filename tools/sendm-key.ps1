# 센드엠 값 셋을 물어서 서버의 secrets/real.env 에 넣는다. 값은 이 PC 화면과 서버 파일에만 남는다.
$ErrorActionPreference = "Stop"
$key = "C:\Users\jsmd9\.ssh\LightsailDefaultKey-ap-northeast-2.pem"
$id = (Read-Host "1/3 센드엠 회원 아이디").Trim()
$sec = Read-Host "2/3 API 인증키 (붙여 넣어도 화면에는 안 보여요)" -AsSecureString
$api = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)).Trim()
$caller = (Read-Host "3/3 발신번호 (센드엠에 등록한 그대로)").Trim()
if (-not $id -or -not $api -or -not $caller) { Write-Host "빈 값이 있어서 멈췄어요. 다시 실행해 주세요."; exit 1 }
foreach ($v in @($id, $api, $caller)) { if ($v -match "[\s'`"]") { Write-Host "값에 띄어쓰기나 따옴표가 있어요. 다시 실행해 주세요."; exit 1 } }
$text = "SENDM_USER_ID=$id`nSENDM_API_KEY=$api`nSENDM_CALLER=$caller`n"
$b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($text))
# 예전에 넣은 SENDM_ 줄은 지우고, 파일 끝이 줄바꿈으로 끝나게 한 뒤 덧붙인다
$cmd = "f=~/thedu/secrets/real.env; sed -i '/^SENDM_/d' `$f; [ -n `"`$(tail -c1 `$f)`" ] && echo >> `$f; echo $b64 | base64 -d >> `$f; grep -c '^SENDM_' `$f"
$n = ssh -i $key -o BatchMode=yes ubuntu@43.201.199.194 $cmd
if ("$n".Trim() -eq "3") { Write-Host "서버에 세 값을 넣었어요. Claude에게 '넣었어요'라고 알려 주세요." } else { Write-Host "넣지 못했어요. 이 화면을 Claude에게 보여 주세요. ($n)" }
