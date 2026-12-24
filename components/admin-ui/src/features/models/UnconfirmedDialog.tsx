import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'

// A change that was saved while not every gateway copy has shown it.
export type Unconfirmed = { title: string; detail: string }

export function UnconfirmedDialog({ notice, onClose }: { notice: Unconfirmed | null; onClose: () => void }) {
  return <Dialog open={!!notice} onOpenChange={open => { if (!open) onClose() }}>
    <DialogContent showCloseButton={false}><DialogHeader><DialogTitle className="wrap-anywhere">{notice?.title}</DialogTitle></DialogHeader>
      <p className="text-[15px]" role="status">{notice?.detail}</p>
      <div className="flex justify-end"><Button onClick={onClose}>Close</Button></div>
    </DialogContent>
  </Dialog>
}
