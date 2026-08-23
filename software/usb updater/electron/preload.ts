import { contextBridge, ipcRenderer } from 'electron'

type Listener<T> = (payload: T) => void

function subscribe<T>(channel: string, listener: Listener<T>) {
  const wrapped = (_event: Electron.IpcRendererEvent, payload: T) => listener(payload)
  ipcRenderer.on(channel, wrapped)
  return () => ipcRenderer.removeListener(channel, wrapped)
}

contextBridge.exposeInMainWorld('t1osUpdater', {
  getLogo: () => ipcRenderer.invoke('updater:logo'),
  detectUpdate: () => ipcRenderer.invoke('update:detect'),
  chooseUpdate: () => ipcRenderer.invoke('update:choose'),
  listTargets: () => ipcRenderer.invoke('usb:list'),
  startUpdate: (request: unknown) => ipcRenderer.invoke('update:start', request),
  onProgress: (listener: Listener<unknown>) => subscribe('update:progress', listener),
  onState: (listener: Listener<unknown>) => subscribe('update:state', listener),
  onLog: (listener: Listener<unknown>) => subscribe('update:log', listener),
})
