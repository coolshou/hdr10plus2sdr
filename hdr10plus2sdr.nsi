; Script generated with the Venis Install Wizard

; Define your application name
!define APPNAME "hdr10plus2sdr"
!define APPVERSION "1.0"
!define APPFileVersion "1.0.01.01"
!define APPNAMEANDVERSION "${APPNAME} ${APPVERSION}"
!define APPDOMAIN "coolshou.idv.tw"

!define PRODUCT_REG_KEY "Microsoft\Windows\CurrentVersion\Uninstall\${APPNAME}"
!define APPURL "https://github.com/coolshou/${APPNAME}"
; Main Install settings
Name "${APPNAMEANDVERSION}"
InstallDir "$PROGRAMFILES\${APPNAME}"
InstallDirRegKey HKLM "Software\${APPNAME}" ""
OutFile "..\${APPNAME}-setup-${APPFileVersion}.exe"

; Use compression
SetCompressor LZMA

; Modern interface settings
!include "MUI.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"
!define MUI_ABORTWARNING
!define MUI_ICON "image\${APPNAME}.ico"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

; Set languages (first is default language)
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "TradChinese"
!insertmacro MUI_RESERVEFILE_LANGDLL

VIProductVersion ${APPFileVersion}
VIAddVersionKey /LANG=${LANG_ENGLISH} "ProductName" "${APPNAME}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "ProductVersion" "${APPVERSION}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "Comments" "HDR10+ to SDR converter"
VIAddVersionKey /LANG=${LANG_ENGLISH} "CompanyName" "${APPDOMAIN}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "LegalTrademarks" "${APPNAME} is a trademark of ${APPDOMAIN}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "LegalCopyright" "(C)2026 ${APPDOMAIN}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "FileDescription" "${APPNAME}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "FileVersion" "${APPFileVersion}"

Section "hdr10plus2sdr" Section1

	; Set Section properties
	SetOverwrite on

	; Set Section Files and Shortcuts
	SetOutPath "$INSTDIR\"
  SetRegView 64
	File "dist\${APPNAME}.exe"
	SetOutPath "$INSTDIR\image\"
	File "image\${APPNAME}.ico"
	;CreateShortCut "$DESKTOP\hdr10plus2sdr.lnk" "$INSTDIR\hdr10plus2sdr.exe"
	CreateDirectory "$SMPROGRAMS\${APPNAME}"
	CreateShortCut "$SMPROGRAMS\${APPNAME}\${APPNAME}.lnk" "$INSTDIR\${APPNAME}.exe"
	CreateShortCut "$SMPROGRAMS\${APPNAME}\Uninstall.lnk" "$INSTDIR\uninstall.exe"

SectionEnd

Section -FinishSection

	WriteRegStr HKLM "Software\${APPNAME}" "" "$INSTDIR"
	WriteRegStr HKLM "Software\${PRODUCT_REG_KEY}" "DisplayName" "${APPNAME}"
	WriteRegStr HKLM "Software\${PRODUCT_REG_KEY}" "DisplayIcon" "$INSTDIR\image\${APPNAME}.ico"
	WriteRegStr HKLM "Software\${PRODUCT_REG_KEY}" "Publisher" "${APPDOMAIN}"
	WriteRegStr HKLM "Software\${PRODUCT_REG_KEY}" "DisplayVersion" "${APPFileVersion}"
	WriteRegStr HKLM "Software\${PRODUCT_REG_KEY}" "HelpLink" "${APPURL}"
	WriteRegDWORD HKLM "Software\${PRODUCT_REG_KEY}" "NoModify" "1"
	WriteRegDWORD HKLM "Software\${PRODUCT_REG_KEY}" "NoRepair" "1"
	WriteRegStr HKLM "Software\${PRODUCT_REG_KEY}" "UninstallString" "$INSTDIR\uninstall.exe"
	WriteUninstaller "$INSTDIR\uninstall.exe"
	# size
	${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
	IntFmt $0 "0x%08X" $0
	WriteRegDWORD HKLM "Software\${PRODUCT_REG_KEY}" "EstimatedSize" "$0"
SectionEnd

; Modern install component descriptions
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
	!insertmacro MUI_DESCRIPTION_TEXT ${Section1} ""
!insertmacro MUI_FUNCTION_DESCRIPTION_END

;Uninstall section
Section Uninstall
	SetRegView 64

	;Remove from registry...
	DeleteRegKey HKLM "Software\${PRODUCT_REG_KEY}"
	DeleteRegKey HKLM "SOFTWARE\${APPNAME}"

	; Delete self
	Delete "$INSTDIR\uninstall.exe"

	; Delete Shortcuts
	;Delete "$DESKTOP\hdr10plus2sdr.lnk"
	Delete "$SMPROGRAMS\${APPNAME}\${APPNAME}.lnk"
	Delete "$SMPROGRAMS\${APPNAME}\Uninstall.lnk"

	; Clean up hdr10plus2sdr
	Delete "$INSTDIR\${APPNAME}.exe"
	Delete "$INSTDIR\image\${APPNAME}.ico"

	; Remove remaining directories
	RMDir "$SMPROGRAMS\${APPNAME}"
	RMDir "$INSTDIR\image\"
	RMDir "$INSTDIR\"

SectionEnd

; On initialization
Function .onInit

	;!insertmacro MUI_LANGDLL_DISPLAY
	${If} ${RunningX64} 
		SetRegView 64
		${EnableX64FSRedirection} 
		strcpy $INSTDIR "$PROGRAMFILES64\${APPNAME}"		
	${else}
		MessageBox MB_OK "Sorry this application runs only on x64 machines"
		Abort
	${EndIf}

FunctionEnd		
; eof