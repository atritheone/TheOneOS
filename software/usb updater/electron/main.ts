import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  nativeImage,
  powerSaveBlocker,
} from 'electron'
import { execFile, spawn, type ChildProcessWithoutNullStreams } from 'node:child_process'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'

interface UpdateInfo {
  path: string
  name: string
  bytes: number
  sizeMiB: number
  sha256: string
  fromVersion: string
  toVersion: string
  changedFiles: number
  deletedFiles: number
  kernelRelease: string
  userAccountRequired: false
}

interface UpdateTarget {
  diskNumber: number
  serialNumber: string
  model: string
  driveLetter: string
  label: string
  version: string
  size: number
  sizeGiB: number
  hasUser: boolean
}

interface UpdateRequest {
  bundlePath: string
  diskNumber: number
  serialNumber: string
}

let mainWindow: BrowserWindow | null = null
let activeProcess: ChildProcessWithoutNullStreams | null = null
let powerSaveBlockerId: number | null = null

const productName = 'The One OS USB Updater'
const logoPath = app.isPackaged
  ? path.join(process.resourcesPath, 't1os-logo-black-transparent.png')
  : path.resolve(__dirname, '..', '..', '..', 'flash', 'T1OS Logo - Black Transparent.png')
const updateScriptPath = app.isPackaged
  ? path.join(process.resourcesPath, 'scripts', 'apply t1os usb update.ps1')
  : path.resolve(__dirname, '..', '..', '..', 'scripts', 'deployment', 'apply t1os usb update.ps1')

const appIcon = nativeImage.createFromPath(logoPath)
if (appIcon.isEmpty()) throw new Error(`The One OS logo could not be loaded: ${logoPath}`)

app.setName(productName)
app.setAppUserModelId('t1os.usb-updater')

function send(channel: string, payload: unknown) {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send(channel, payload)
}

function stripAnsi(value: string) {
  return value.replace(/[\u001B\u009B][[\]()#;?]*(?:(?:(?:[a-zA-Z\d]*(?:;[-a-zA-Z\d/#&.:=?%@~_]+)*)?\u0007)|(?:(?:\d{1,4}(?:[;:]\d{0,4})*)?[\dA-PR-TZcf-nq-uy=><~]))/g, '')
}

function lastJson(stdout: string) {
  const line = stdout.split(/\r?\n/).map((item) => item.trim()).reverse()
    .find((item) => item.startsWith('{'))
  if (!line) throw new Error('PowerShell did not return updater data.')
  return JSON.parse(line) as Record<string, unknown>
}

function runPowerShell(args: string[], timeout = 180_000): Promise<Record<string, unknown>> {
  if (!existsSync(updateScriptPath)) return Promise.reject(new Error('the bundled USB updater is missing.'))
  return new Promise((resolve, reject) => {
    execFile(
      'pwsh.exe',
      ['-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', updateScriptPath, ...args],
      { windowsHide: true, timeout, encoding: 'utf8', maxBuffer: 4 * 1024 * 1024 },
      (error, stdout, stderr) => {
        if (error) {
          reject(new Error(stripAnsi(stderr || stdout || error.message).trim()))
          return
        }
        try {
          resolve(lastJson(stdout))
        } catch (parseError) {
          reject(parseError)
        }
      },
    )
  })
}

function roundGiB(bytes: number) {
  return Math.round((bytes / (1024 ** 3)) * 100) / 100
}

function validateUpdate(value: Record<string, unknown>, bundlePath: string): UpdateInfo {
  const resolved = path.resolve(bundlePath)
  const bytes = Number(value.bytes)
  const info: UpdateInfo = {
    path: resolved,
    name: path.basename(resolved),
    bytes,
    sizeMiB: Math.round((bytes / (1024 ** 2)) * 10) / 10,
    sha256: String(value.sha256 ?? ''),
    fromVersion: String(value.fromVersion ?? ''),
    toVersion: String(value.toVersion ?? ''),
    changedFiles: Number(value.changedFiles),
    deletedFiles: Number(value.deletedFiles),
    kernelRelease: String(value.kernelRelease ?? ''),
    userAccountRequired: false,
  }
  if (
    !existsSync(resolved) || !statSync(resolved).isFile() || statSync(resolved).size !== bytes ||
    !/^\d+(?:\.\d+)*(?:[a-z]+)?$/.test(info.fromVersion) ||
    !/^\d+(?:\.\d+)*(?:[a-z]+)?$/.test(info.toVersion) ||
    !/^[0-9a-f]{64}$/.test(info.sha256) ||
    !Number.isInteger(info.changedFiles) || info.changedFiles < 1 ||
    !Number.isInteger(info.deletedFiles) || info.deletedFiles < 0 ||
    !info.kernelRelease
  ) throw new Error('the selected file is not a valid The One OS USB update.')
  return info
}

async function inspectUpdate(bundlePath: string) {
  const resolved = path.resolve(bundlePath)
  if (path.extname(resolved).toLowerCase() !== '.t1os' || !existsSync(resolved)) {
    throw new Error('select an existing The One OS update ending in .t1os.')
  }
  const value = await runPowerShell(['-InspectBundle', '-BundlePath', resolved])
  return validateUpdate(value, resolved)
}

function portableDirectory() {
  const portableDir = process.env.PORTABLE_EXECUTABLE_DIR
  return portableDir ? path.resolve(portableDir) : path.dirname(process.execPath)
}

async function detectUpdate(): Promise<UpdateInfo | null> {
  const directories = app.isPackaged
    ? [portableDirectory()]
    : [path.resolve(__dirname, '..', '..', '..', 'environment', 'hardware')]
  const results: UpdateInfo[] = []
  for (const directory of directories) {
    if (!existsSync(directory)) continue
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      if (!entry.isFile() || !/update\.t1os$/i.test(entry.name)) continue
      try {
        results.push(await inspectUpdate(path.join(directory, entry.name)))
      } catch {
        // Invalid adjacent files are ignored during automatic detection.
      }
    }
  }
  return results.length === 1 ? results[0] : null
}

async function chooseUpdate() {
  if (activeProcess) throw new Error('wait for the current update to finish.')
  const result = await dialog.showOpenDialog(mainWindow!, {
    title: 'Select The One OS USB update',
    properties: ['openFile'],
    filters: [{ name: 'The One OS USB update', extensions: ['t1os'] }],
  })
  if (result.canceled || result.filePaths.length !== 1) return null
  return inspectUpdate(result.filePaths[0])
}

function validateTarget(value: unknown): UpdateTarget {
  if (!value || typeof value !== 'object') throw new Error('USB target data was invalid.')
  const item = value as Record<string, unknown>
  const size = Number(item.size)
  const target: UpdateTarget = {
    diskNumber: Number(item.diskNumber),
    serialNumber: String(item.serialNumber ?? '').trim(),
    model: String(item.model ?? '').trim(),
    driveLetter: String(item.driveLetter ?? '').trim(),
    label: String(item.label ?? '').trim(),
    version: String(item.version ?? '').trim(),
    size,
    sizeGiB: roundGiB(size),
    hasUser: item.hasUser === true,
  }
  if (
    !Number.isInteger(target.diskNumber) || target.diskNumber < 1 ||
    !target.serialNumber || !target.model || !/^[A-Z]$/.test(target.driveLetter) ||
    !/^\d+(?:\.\d+)*(?:[a-z]+)?$/.test(target.version) ||
    !Number.isSafeInteger(size) || size <= 0
  ) throw new Error('USB target data was invalid.')
  return target
}

async function listTargets() {
  if (activeProcess) throw new Error('wait for the current update to finish.')
  const value = await runPowerShell(['-ListTargets'], 45_000)
  const raw = Array.isArray(value.targets) ? value.targets : []
  return raw.map(validateTarget)
}

function validateRequest(value: unknown): UpdateRequest {
  if (!value || typeof value !== 'object') throw new Error('update details were not supplied.')
  const request = value as Record<string, unknown>
  const result: UpdateRequest = {
    bundlePath: typeof request.bundlePath === 'string' ? request.bundlePath : '',
    diskNumber: Number(request.diskNumber),
    serialNumber: typeof request.serialNumber === 'string' ? request.serialNumber : '',
  }
  if (!result.bundlePath || !Number.isInteger(result.diskNumber) || result.diskNumber < 1 || !result.serialNumber) {
    throw new Error('select an update and a compatible T1OS USB.')
  }
  return result
}

function pipeLines(
  child: ChildProcessWithoutNullStreams,
  stream: 'stdout' | 'stderr',
  onLine: (line: string) => void,
) {
  let remainder = ''
  child[stream].setEncoding('utf8')
  child[stream].on('data', (chunk: string) => {
    const lines = (remainder + stripAnsi(chunk)).split(/\r?\n/)
    remainder = lines.pop() ?? ''
    for (const line of lines) if (line.trim()) onLine(line.trim())
  })
  child[stream].on('end', () => {
    if (remainder.trim()) onLine(remainder.trim())
  })
}

function emitProgress(stage: UpdateProgress['stage'], percent: number, message: string) {
  send('update:progress', { stage, percent, message })
}

interface UpdateProgress {
  stage: 'idle' | 'validating' | 'updating' | 'verifying' | 'complete' | 'error'
}

async function startUpdate(value: unknown) {
  if (activeProcess) return { accepted: false, message: 'an update is already running.' }
  let request: UpdateRequest
  let bundle: UpdateInfo
  try {
    request = validateRequest(value)
    bundle = await inspectUpdate(request.bundlePath)
    const target = (await listTargets()).find((candidate) => (
      candidate.diskNumber === request.diskNumber &&
      candidate.serialNumber === request.serialNumber
    ))
    if (!target) throw new Error('the selected USB is no longer connected or eligible.')
    if (target.version !== bundle.fromVersion) {
      throw new Error(`this update requires T1OS ${bundle.fromVersion}; the USB is ${target.version}.`)
    }
  } catch (error) {
    return { accepted: false, message: error instanceof Error ? error.message : String(error) }
  }

  emitProgress('validating', 0, 'validating the update and USB version…')
  send('update:state', { running: true })
  const child = spawn(
    'pwsh.exe',
    [
      '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
      '-File', updateScriptPath, '-Apply', '-BundlePath', bundle.path,
      '-DiskNumber', String(request.diskNumber), '-SerialNumber', request.serialNumber,
    ],
    {
      windowsHide: true,
      cwd: path.dirname(updateScriptPath),
      env: { ...process.env, NO_COLOR: '1', TERM: 'dumb' },
    },
  )
  activeProcess = child
  powerSaveBlockerId = powerSaveBlocker.start('prevent-app-suspension')

  pipeLines(child, 'stdout', (line) => {
    try {
      const event = JSON.parse(line) as Record<string, unknown>
      if (event.type === 'progress') {
        const percent = Math.max(0, Math.min(100, Number(event.progress)))
        const stage = percent < 15 ? 'validating' : percent < 90 ? 'updating' : 'verifying'
        emitProgress(stage, percent, String(event.message ?? 'updating the USB…'))
        return
      }
      if (event.type === 'complete') {
        send('update:log', { line: `updated ${event.fromVersion} to ${event.toVersion}`, error: false })
        return
      }
    } catch {
      // Non-JSON output remains available in details.
    }
    send('update:log', { line, error: false })
  })
  pipeLines(child, 'stderr', (line) => send('update:log', { line, error: true }))

  let completed = false
  const finish = (exitCode: number | null) => {
    if (completed) return
    completed = true
    const succeeded = exitCode === 0
    activeProcess = null
    if (powerSaveBlockerId !== null && powerSaveBlocker.isStarted(powerSaveBlockerId)) {
      powerSaveBlocker.stop(powerSaveBlockerId)
    }
    powerSaveBlockerId = null
    if (succeeded) {
      emitProgress('complete', 100, `The One OS ${bundle.toVersion} is ready. You can safely close the updater.`)
    } else {
      emitProgress('error', 0, 'the USB could not be updated. Its previous version was restored where possible.')
    }
    send('update:state', { running: false, succeeded, exitCode })
  }
  child.once('error', (error) => {
    send('update:log', { line: `could not start the USB updater: ${error.message}`, error: true })
    finish(null)
  })
  child.once('close', finish)
  return { accepted: true }
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 500,
    height: 700,
    minWidth: 500,
    minHeight: 700,
    backgroundColor: '#f7f7f4',
    title: productName,
    icon: appIcon,
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  })
  mainWindow.once('ready-to-show', () => mainWindow?.show())
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  mainWindow.webContents.on('will-navigate', (event) => event.preventDefault())
  mainWindow.on('close', (event) => {
    if (!activeProcess) return
    event.preventDefault()
    void dialog.showMessageBox(mainWindow!, {
      type: 'warning',
      title: 'Update in progress',
      message: 'Keep USB Updater open until installation and verification finish.',
      buttons: ['ok'],
    })
  })
  const devServerUrl = process.env.VITE_DEV_SERVER_URL
  if (devServerUrl) void mainWindow.loadURL(devServerUrl)
  else void mainWindow.loadFile(path.join(__dirname, '..', 'dist', 'index.html'))
  mainWindow.on('closed', () => { mainWindow = null })
}

app.whenReady().then(() => {
  app.setAboutPanelOptions({
    applicationName: productName,
    applicationVersion: app.getVersion(),
    iconPath: logoPath,
  })
  ipcMain.handle('updater:logo', () => `data:image/png;base64,${readFileSync(logoPath).toString('base64')}`)
  ipcMain.handle('update:detect', () => detectUpdate())
  ipcMain.handle('update:choose', () => chooseUpdate())
  ipcMain.handle('usb:list', () => listTargets())
  ipcMain.handle('update:start', (_event, value: unknown) => startUpdate(value))
  createWindow()
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
