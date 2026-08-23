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

type UpdateStage = 'idle' | 'validating' | 'updating' | 'verifying' | 'complete' | 'error'

interface UpdateProgress {
  stage: UpdateStage
  percent: number
  message: string
}

interface UpdateState {
  running: boolean
  succeeded?: boolean
  exitCode?: number | null
}

interface UpdateLog {
  line: string
  error: boolean
}

interface Window {
  t1osUpdater: {
    getLogo: () => Promise<string>
    detectUpdate: () => Promise<UpdateInfo | null>
    chooseUpdate: () => Promise<UpdateInfo | null>
    listTargets: () => Promise<UpdateTarget[]>
    startUpdate: (request: {
      bundlePath: string
      diskNumber: number
      serialNumber: string
    }) => Promise<{ accepted: boolean; message?: string }>
    onProgress: (listener: (progress: UpdateProgress) => void) => () => void
    onState: (listener: (state: UpdateState) => void) => () => void
    onLog: (listener: (entry: UpdateLog) => void) => () => void
  }
}
