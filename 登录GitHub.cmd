@echo off
chcp 65001 >nul
title 登录 GitHub（dyvid）
echo.
echo  即将打开 GitHub 授权流程。
echo  1) 终端里会出现一个一次性代码，形如 XXXX-XXXX
echo  2) 浏览器会打开 https://github.com/login/device
echo  3) 把代码粘进去，点 Authorize
echo.
echo  授权完成后这个窗口会自动关闭，回到对话里说一声即可。
echo.
pause
gh auth login --hostname github.com --git-protocol https --web
echo.
echo  === 登录结果 ===
gh auth status
echo.
pause
