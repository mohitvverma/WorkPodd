import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { loginWithCredentials } from './services/auth';
import { AnimatePresence } from 'framer-motion';
import { Menu } from 'lucide-react';
import { useChatStore } from './store/chatStore';
import { websocketService } from './services/websocket';
import etechLogo from './assets/etech-logo.png';
import { Sidebar } from './components/Sidebar';
import { ChatMessage } from './components/ChatMessage';
import { ChatInput } from './components/ChatInput';
import { WelcomeScreen } from './components/WelcomeScreen';
import { ThinkingDots } from './components/ThinkingDots';

function App() {
  const isSidebarOpen = useChatStore((s) => s.isSidebarOpen);
  const toggleSidebar = useChatStore((s) => s.toggleSidebar);
  const isConnected = useChatStore((s) => s.isConnected);
  const currentConversationId = useChatStore((s) => s.currentConversationId);
  const conversations = useChatStore((s) => s.conversations);
  const currentMessage = useChatStore((s) => s.currentMessage);
  const isStreaming = useChatStore((s) => s.isStreaming);
  const isWaitingForResponse = useChatStore((s) => s.isWaitingForResponse);
  const agentThinking = useChatStore((s) => s.agentThinking);
  const toolExecutionCount = useChatStore((s) => s.currentToolExecutions.size);
  const setUser = useChatStore((s) => s.setUser);
  const isAuthenticated = useChatStore((s) => s.isAuthenticated);

  const chatContainerRef = useRef<HTMLDivElement>(null);
  const shouldAutoScroll = useRef(true);
  const [empId, setEmpId] = useState('');
  const [password, setPassword] = useState('');
  const [authError, setAuthError] = useState('');

  const currentConversation = useMemo(
    () => conversations.find((c) => c.id === currentConversationId),
    [conversations, currentConversationId]
  );
  const hasMessages = currentConversation && currentConversation.messages.length > 0;
  const isLoggedIn = isAuthenticated;

  const hasVisibleContent = Boolean(
    currentMessage && (
      currentMessage.content ||
      toolExecutionCount > 0 ||
      agentThinking
    )
  );
  const showThinkingDots = (isWaitingForResponse || isStreaming) && !currentMessage && !hasVisibleContent;

  // Initialize WebSocket connection
  useEffect(() => {
    if (!isLoggedIn) {
      websocketService.disconnect();
      return;
    }

    websocketService.connect();

    return () => {
      websocketService.disconnect();
    };
  }, [isLoggedIn]);

  // Auto-scroll to bottom on new messages, tool executions, and thinking dots
  useEffect(() => {
    if (shouldAutoScroll.current && chatContainerRef.current) {
      chatContainerRef.current.scrollTop = chatContainerRef.current.scrollHeight;
    }
  }, [currentConversation?.messages, currentMessage?.content, toolExecutionCount, showThinkingDots]);

  const handleScroll = useCallback(() => {
    if (chatContainerRef.current) {
      const { scrollTop, scrollHeight, clientHeight } = chatContainerRef.current;
      const isAtBottom = scrollHeight - scrollTop - clientHeight < 100;
      shouldAutoScroll.current = isAtBottom;
    }
  }, []);

  // Hide sidebar during active chat on mobile
  useEffect(() => {
    if (isStreaming && window.innerWidth < 768) {
      useChatStore.setState({ isSidebarOpen: false });
    }
  }, [isStreaming]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedEmpId = empId.trim();
    if (!trimmedEmpId) {
      setAuthError('Employee ID is required');
      return;
    }
    if (!password) {
      setAuthError('Password is required');
      return;
    }
    try {
      const { access_token } = await loginWithCredentials(trimmedEmpId, password);
      setUser({ emp_id: trimmedEmpId, token: access_token, role: '' });
      setEmpId('');
      setPassword('');
      setAuthError('');
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Login failed');
    }
  };

  if (!isLoggedIn) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-slate-900 flex items-center justify-center p-6">
        <div className="w-full max-w-md bg-white/95 backdrop-blur rounded-2xl shadow-2xl border border-white/20 p-8">
          <div className="text-center space-y-4">
            <div className="inline-flex items-center justify-center w-20 h-20 rounded-2xl bg-white shadow-lg p-2">
              <img src={etechLogo} alt="Etech" className="w-full h-full object-contain" />
            </div>
            <div>
              <h1 className="text-2xl font-bold text-gray-900">ShopAssist AI</h1>
              <p className="text-sm text-gray-600">Sign in to process refund requests</p>
            </div>
          </div>

          <form onSubmit={handleLogin} className="mt-8 space-y-4">
            <div className="space-y-2">
              <label className="text-xs font-semibold text-gray-700">Username</label>
              <input
                type="text"
                value={empId}
                onChange={(e) => setEmpId(e.target.value)}
                className="w-full px-4 py-3 rounded-xl border border-gray-200 focus:border-blue-500 focus:ring-2 focus:ring-blue-200 outline-none transition-all"
                placeholder="Enter your username"
                autoComplete="username"
              />
            </div>
            <div className="space-y-2">
              <label className="text-xs font-semibold text-gray-700">Password</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-4 py-3 rounded-xl border border-gray-200 focus:border-blue-500 focus:ring-2 focus:ring-blue-200 outline-none transition-all"
                placeholder="Enter your password"
                autoComplete="current-password"
              />
            </div>
            {authError && (
              <div className="text-sm text-red-600 bg-red-50 border border-red-200 rounded-lg px-3 py-2">
                {authError}
              </div>
            )}
            <button
              type="submit"
              className="w-full py-3 rounded-xl bg-gradient-to-r from-blue-600 to-purple-600 text-white font-semibold shadow-md hover:shadow-lg transition-all"
            >
              Sign in
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="h-screen flex overflow-hidden bg-gray-50 dark:bg-gray-900">
      {/* Sidebar */}
      <AnimatePresence mode="wait">
        {isSidebarOpen && <Sidebar />}
      </AnimatePresence>

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col relative">
        {/* Header */}
        <header className="bg-white dark:bg-gray-800 border-b border-gray-200 dark:border-gray-700 px-4 py-3 flex items-center justify-between">
          <div className="flex items-center gap-3">
            {!isSidebarOpen && (
              <button
                type="button"
                onClick={toggleSidebar}
                aria-label="Toggle sidebar"
                className="p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded-lg transition-colors"
              >
                <Menu className="w-5 h-5 text-gray-600 dark:text-gray-300" />
              </button>
            )}
            <img src={etechLogo} alt="Etech" className="w-8 h-8 object-contain" />
            <div className="space-y-0.5">
              <h1 className="font-semibold text-gray-900 dark:text-gray-100">
                {currentConversation?.title || 'ShopAssist AI'}
              </h1>
              <p className={`text-xs ${isConnected ? 'text-gray-500 dark:text-gray-400' : 'text-amber-500 dark:text-amber-400'}`}>
                {isConnected ? 'Ready to help' : 'Reconnecting…'}
              </p>
            </div>
          </div>
        </header>

        {/* Chat Messages Area */}
        <div
          ref={chatContainerRef}
          onScroll={handleScroll}
          role="log"
          aria-label="Chat messages"
          aria-live="polite"
          className="flex-1 overflow-y-auto p-6"
        >
          {!hasMessages && !currentMessage ? (
            <WelcomeScreen />
          ) : (
            <div className="max-w-4xl mx-auto space-y-6">
              {/* Existing Messages */}
              {currentConversation?.messages.map((message) => (
                <ChatMessage key={message.id} message={message} />
              ))}

              {/* Thinking Indicator - Shows immediately when user sends message */}
              {showThinkingDots && (
                <div className="flex gap-4 justify-start mb-6">
                  <div className="flex-shrink-0 w-8 h-8 rounded-full bg-white border border-gray-200 flex items-center justify-center p-1">
                    <img src={etechLogo} alt="Etech" className="w-full h-full object-contain" />
                  </div>
                  <div className="flex-1 max-w-3xl">
                    <ThinkingDots agentThinking={agentThinking} />
                  </div>
                </div>
              )}

              {/* Current Streaming Message */}
              {currentMessage && (hasVisibleContent || isStreaming) && (
                <ChatMessage message={currentMessage} isStreaming={isStreaming} />
              )}
            </div>
          )}
        </div>

        {/* Input Area */}
        <ChatInput />
      </div>
    </div>
  );
}

export default App;
