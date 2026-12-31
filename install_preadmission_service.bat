@echo off
title CCS HAU Pre-Admission - Permanent IIS Service Installer
echo Requesting Administrator privileges to install HAUPreadmission Windows Service...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -NoExit -File \"D:\Preadmission\install_preadmission_service.ps1\"'"
