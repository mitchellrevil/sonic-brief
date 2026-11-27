import { useEffect, useState } from 'react';
import { MessageCircle } from 'lucide-react';
import { exposeFeature } from "@/lib/telemetry";
import { Button } from '@/components/ui/button';
import { useRecordingAnalysisChat } from '@/features/recordings/agent-chat/useRecordingAnalysisChat';
import { DesktopChatPanel } from '@/components/chat/DesktopChatPanel';
import { MobileChatModal } from '@/components/chat/MobileChatModal';

interface ChatInterfaceProps {
  jobId: string;
  isMobile: boolean;
  isTinyScreen: boolean;
  isOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  onAnalysisUpdated?: (analysisText: string) => void;
}

/** Adaptive chat orchestrator - delegates to DesktopChatPanel or MobileChatModal */
export function ChatInterface({ jobId, isMobile, isTinyScreen, isOpen: isOpenProp, onOpenChange, onAnalysisUpdated }: ChatInterfaceProps) {
  const [isOpen, setIsOpen] = useState<boolean>(isOpenProp ?? false);
  const [isExpanded, setIsExpanded] = useState(false);

  // Sync with controlled prop
  useEffect(() => {
    if (typeof isOpenProp === 'boolean') {
      setIsOpen(isOpenProp);
    }
  }, [isOpenProp]);

  const changeOpen = (open: boolean) => {
    setIsOpen(open);
    onOpenChange?.(open);
  };

  // Reset expanded state when switching to mobile
  useEffect(() => {
    if (!isMobile && isOpen) {
      setIsExpanded(false);
    }
  }, [isMobile, isOpen]);

  // Use shared chat logic hook
  const {
    messages,
    input,
    setInput,
    isLoading,
    error,
    activeToolInvocations,
    messagesEndRef,
    handleSubmit,
    handleApproveTool,
    handleRejectTool,
    handleClearHistory,
    handleCancel,
  } = useRecordingAnalysisChat({ jobId, onAnalysisUpdated });

  useEffect(() => {
    if (isOpen) exposeFeature("analysis_chat", { job_id: jobId });
  }, [isOpen, jobId]);

  // Hide chat button on mobile - parent controls visibility
  if (!isOpen && isMobile) {
    return null;
  }

  // Closed state: show open button (desktop only)
  if (!isOpen) {
    return (
      <Button
        onClick={() => changeOpen(true)}
        className="fixed bottom-6 right-6 z-50 rounded-full h-14 w-14 sm:h-16 sm:w-16 p-0 shadow-lg"
        size={isTinyScreen ? 'sm' : 'default'}
      >
        <MessageCircle className={`${isTinyScreen ? 'h-5 w-5' : 'h-6 w-6'}`} />
      </Button>
    );
  }

  // Mobile: Full-screen modal
  if (isMobile) {
    return (
      <MobileChatModal
        messages={messages}
        input={input}
        setInput={setInput}
        isLoading={isLoading}
        error={error}
        activeToolInvocations={activeToolInvocations}
        onApproveTool={handleApproveTool}
        onRejectTool={handleRejectTool}
        isTinyScreen={isTinyScreen}
        onClose={() => { handleCancel(); changeOpen(false); }}
        onClearHistory={handleClearHistory}
        onSubmit={handleSubmit}
        messagesEndRef={messagesEndRef}
      />
    );
  }

  // Desktop: Floating card with minimize/maximize
  return (
    <DesktopChatPanel
      messages={messages}
      input={input}
      setInput={setInput}
      isLoading={isLoading}
      error={error}
      activeToolInvocations={activeToolInvocations}
      onApproveTool={handleApproveTool}
      onRejectTool={handleRejectTool}
      isExpanded={isExpanded}
      onToggleExpanded={() => setIsExpanded(!isExpanded)}
      onClose={() => { handleCancel(); changeOpen(false); }}
      onClearHistory={handleClearHistory}
      onSubmit={handleSubmit}
      messagesEndRef={messagesEndRef}
    />
  );
}
