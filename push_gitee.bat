@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo  推送到 Gitee
echo ============================================
echo.

echo [1/2] 检查远程仓库是否存在...
git ls-remote gitee >nul 2>&1
if errorlevel 1 (
  echo.
  echo [失败] Gitee 仓库还不存在，需要先创建：
  echo.
  echo   方式 A（推荐）：从 GitHub 一键导入
  echo     https://gitee.com/projects/new/import
  echo     仓库地址填：https://github.com/shuiyu67/kitten4-agent.git
  echo.
  echo   方式 B：手动新建空仓库
  echo     https://gitee.com/projects/new
  echo     仓库名填：kitten4-agent
  echo     不要勾选「使用 Readme 初始化」（否则会有冲突）
  echo.
  echo 创建完再双击本脚本。
  echo.
  pause
  exit /b 1
)

echo       仓库已存在。
echo.

echo [2/2] 推送 main 分支和 tag...
git push gitee main
git push gitee --tags

echo.
if errorlevel 1 (
  echo [失败] 推送出错。若是认证问题，请确认 Gitee 账号 shuiyu1123 的凭据有效。
) else (
  echo [完成] https://gitee.com/shuiyu1123/kitten4-agent
)
echo.
pause
