@echo off
chcp 936 >nul
title 闪动校园代跑工具
set "ACC="

:login
cls
echo ==========================================
echo     闪动校园代跑工具 v1.4
echo ========== 第一层：账号（仅 HAR） =======
echo ------------------------------------------
echo   1. 导入 HAR（保存账号 + 设备码）
echo   2. 查看已导入账号
echo   3. 退出
echo ==========================================
set /p c=请选择（1-3）:
if "%c%"=="1" goto import_har
if "%c%"=="2" goto show_accounts
if "%c%"=="3" exit
goto login

:import_har
cls
echo 把 HAR 文件拖到这个窗口（或粘贴完整路径），回车：
set /p har=HAR 路径:
if "%har%"=="" goto login
闪动校园代跑.exe import --har "%har%"
echo.
set /p cont=导入完成，直接进入模式选择？(Y/N):
if /i "%cont%"=="Y" goto menu
goto login

:show_accounts
cls
闪动校园代跑.exe accounts
echo.
pause
goto login

:menu
cls
echo ==========================================
echo     闪动校园代跑工具 v1.4
echo ========== 第二层：模式 =================
echo ------------------------------------------
echo   1. 阳光跑（3.2km / 6分40秒 / 步频170）
echo   2. 自由跑（3.2km / 6分40秒 / 步频170）
echo   3. 查询方案和围栏
echo   4. 自定义参数
echo   5. 返回登录
echo ==========================================
set /p c=请选择（1-5）:
if "%c%"=="1" goto sun
if "%c%"=="2" goto free
if "%c%"=="3" goto info
if "%c%"=="4" goto custom
if "%c%"=="5" goto login
goto menu

:sun
cls
echo 开始阳光跑...
闪动校园代跑.exe sun --distance 3200 --pace 400 --cadence 170
echo.
pause
goto menu

:free
cls
echo 开始自由跑...
闪动校园代跑.exe free --distance 3200 --pace 400 --cadence 170 --fence 0
echo.
pause
goto menu

:info
cls
闪动校园代跑.exe info
echo.
pause
goto menu

:custom
cls
echo 示例：sun --distance 3200 --pace 400 --cadence 170
set /p args=请输入参数（回车返回）:
if "%args%"=="" goto menu
cls
闪动校园代跑.exe %args%
echo.
pause
goto menu