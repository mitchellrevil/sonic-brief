import { AlertTriangle, Loader2, Trash2 } from "lucide-react";
import { useDeleteRecording } from "../data/commands/lifecycle";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";

interface JobDeleteDialogProps {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  jobId: string;
  jobTitle?: string;
  onDeleteSuccess?: () => void;
}

export function JobDeleteDialog({
  isOpen,
  onOpenChange,
  jobId,
  jobTitle = "Recording",
  onDeleteSuccess,
}: JobDeleteDialogProps) {
  const deleteJobMutation = useDeleteRecording(jobId, jobTitle, onDeleteSuccess);
  const isDeleting = deleteJobMutation.isPending;
  const handleDelete = () => {
    onOpenChange(false);
    deleteJobMutation.mutate();
  };
  return (
    <AlertDialog
      open={isOpen}
      onOpenChange={(open) => {
        // Prevent dialog state changes while deletion is in progress
        if (isDeleting && !open) return;
        onOpenChange(open);
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-full bg-destructive/10 text-destructive">
              <AlertTriangle className="h-6 w-6" />
            </div>
            <div>
              <AlertDialogTitle>Delete Recording</AlertDialogTitle>
              <AlertDialogDescription className="text-left">
                Are you sure you want to delete "{jobTitle}"?
              </AlertDialogDescription>
            </div>
          </div>
        </AlertDialogHeader>

        <AlertDialogFooter>
          <AlertDialogCancel disabled={isDeleting}>Cancel</AlertDialogCancel>{" "}
          <AlertDialogAction
            onClick={(e) => {
              e.preventDefault(); // Prevent default to handle deletion manually
              handleDelete();
            }}
            disabled={isDeleting}
            className="bg-destructive text-white font-medium hover:bg-destructive/90"
          >
            {isDeleting ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                <span className="text-white">Deleting...</span>
              </>
            ) : (
              <>
                <Trash2 className="mr-2 h-4 w-4" />
                <span className="text-white">Delete Recording</span>
              </>
            )}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
