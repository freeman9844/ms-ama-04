# 영문·USD 심사 콘솔 복원본 게시 절차

복원 대상 커밋은 `78c6ccc87797b209255795af0de8c20053b1f3de`입니다. 이 커밋은 영어·USD 기본값을 유지하면서 심사 상세 화면의 8개 탭과 타임라인을 복원합니다. 문서 작성 시점에는 브랜치를 푸시하거나 PR을 병합하거나 Azure에 배포하지 않았습니다.

## 1. 브랜치 게시 및 PR 생성

본인이 GitHub에 인증한 PowerShell에서 저장소 루트(`C:\Users\jungwoonlee\orca\projects\ama-agent-04`)를 기준으로 실행합니다. 첫 번째 명령이 성공한 뒤 두 번째 명령을 실행합니다.

```powershell
git -C .worktrees\english-usd push origin 78c6ccc87797b209255795af0de8c20053b1f3de:refs/heads/feat/console-parity-20261125
gh pr create --repo freeman9844/ms-ama-04 --base main --head feat/console-parity-20261125 --title "Restore the full underwriting console for USD applications" --body "Restore the eight-tab review and case timeline while keeping English and USD as defaults."
```

## 2. 병합 및 배포 인계

출력된 PR 링크를 열어 대상 브랜치가 `main`인지 확인하고, GitHub 검사가 통과하면 병합합니다. 병합된 PR 번호를 배포 담당자에게 전달합니다.

배포 범위는 **병합된 소스로 빌드한 `ca-console`만**입니다. 기존 접근 제한과 신규 접수 설정을 유지하며, Functions·다른 서비스·인프라·운영 데이터는 변경하지 않습니다.
