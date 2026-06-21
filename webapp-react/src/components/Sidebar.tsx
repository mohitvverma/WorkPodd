import React, { useState, useMemo, memo, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { websocketService } from '../services/websocket';
import {
  MessageSquare,
  Plus,
  LogOut,
  User,
  X,
  Trash2,
  Search,
  Moon,
  Sun,
} from 'lucide-react';
import { useChatStore } from '../store/chatStore';
import { formatDistanceToNow } from 'date-fns';
import etechLogo from '../assets/etech-logo.png';

export const Sidebar: React.FC = memo(() => {
  const isSidebarOpen = useChatStore((s) => s.isSidebarOpen);
  const toggleSidebar = useChatStore((s) => s.toggleSidebar);
  const conversations = useChatStore((s) => s.conversations);
  const currentConversationId = useChatStore((s) => s.currentConversationId);
  const createConversation = useChatStore((s) => s.createConversation);
  const setCurrentConversation = useChatStore((s) => s.setCurrentConversation);
  const deleteConversation = useChatStore((s) => s.deleteConversation);
  const user = useChatStore((s) => s.user);
  const logout = useChatStore((s) => s.logout);
  const isDarkMode = useChatStore((s) => s.isDarkMode);
  const toggleDarkMode = useChatStore((s) => s.toggleDarkMode);

  const isStreaming = useChatStore((s) => s.isStreaming);

  const handleNewChat = () => {
    if (isStreaming) websocketService.sendCancel();
    const threadId = `thread-${Date.now()}`;
    createConversation(threadId);
  };

  const handleSwitchConversation = useCallback((id: string) => {
    if (isStreaming) websocketService.sendCancel();
    setCurrentConversation(id);
  }, [isStreaming, setCurrentConversation]);

  const [searchQuery, setSearchQuery] = useState('');

  const filteredConversations = useMemo(() => {
    if (!searchQuery.trim()) return conversations;
    const query = searchQuery.toLowerCase();
    return conversations.filter((conv) =>
      conv.title.toLowerCase().includes(query) ||
      conv.messages.some((m) => m.content.toLowerCase().includes(query))
    );
  }, [conversations, searchQuery]);

  const handleDeleteConversation = (e: React.MouseEvent, id: string) => {
    e.stopPropagation();
    if (confirm('Delete this conversation?')) {
      deleteConversation(id);
    }
  };

  if (!isSidebarOpen) return null;

  return (
    <>
      {/* Mobile Overlay */}
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        className="fixed inset-0 bg-black/30 z-40 md:hidden"
        onClick={toggleSidebar}
      />

      {/* Sidebar */}
      <motion.aside
        initial={{ x: '-100%' }}
        animate={{ x: 0 }}
        exit={{ x: '-100%' }}
        transition={{ type: 'spring', damping: 25, stiffness: 200 }}
        className="fixed left-0 top-0 h-screen w-72 bg-gray-900 text-white z-50 flex flex-col shadow-xl md:static"
      >
        {/* Header */}
        <div className="flex items-center justify-between p-4 border-b border-gray-800">
          <div className="flex items-center gap-2">
            <div className="w-8 h-8 bg-white rounded-lg flex items-center justify-center p-0.5">
              <img src={etechLogo} alt="Etech" className="w-full h-full object-contain" />
            </div>
            <span className="font-semibold">ShopAssist AI</span>
          </div>
          <button
            type="button"
            onClick={toggleSidebar}
            className="p-1 hover:bg-gray-800 rounded md:hidden"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* New Chat Button */}
        <div className="p-3 border-b border-gray-800">
          <button
            type="button"
            onClick={handleNewChat}
            aria-label="Start new conversation"
            className="w-full flex items-center gap-2 px-3 py-2.5 bg-white/10 hover:bg-white/20 rounded-lg transition-colors"
          >
            <Plus className="w-5 h-5" />
            <span className="font-medium">New chat</span>
          </button>
        </div>

        {/* Search */}
        <div className="px-3 pt-3">
          <div className="relative">
            <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-gray-500" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search conversations..."
              aria-label="Search conversations"
              className="w-full pl-8 pr-3 py-1.5 bg-white/10 text-sm text-gray-200 placeholder-gray-500 rounded-lg border border-gray-700 focus:border-gray-500 focus:outline-none transition-colors"
            />
          </div>
        </div>

        {/* Conversations List */}
        <div className="flex-1 overflow-y-auto p-3 space-y-2" role="list" aria-label="Conversation list">
          <h3 className="text-xs font-semibold text-gray-400 uppercase tracking-wider mb-2 px-2">
            Your conversations
          </h3>
          <AnimatePresence mode="popLayout">
            {filteredConversations.length === 0 ? (
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                className="text-center text-gray-500 mt-8 px-4"
              >
                <MessageSquare className="w-12 h-12 mx-auto mb-2 opacity-30" />
                <p className="text-sm">{searchQuery ? 'No matching conversations' : 'No conversations yet'}</p>
                <p className="text-xs mt-1">{searchQuery ? 'Try a different search term' : 'Start a new chat to begin'}</p>
              </motion.div>
            ) : (
              filteredConversations.map((conv) => (
                <motion.button
                  key={conv.id}
                  initial={{ opacity: 0, x: -20 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={{ opacity: 0, x: -20 }}
                  onClick={() => handleSwitchConversation(conv.id)}
                  className={`w-full text-left px-3 py-2.5 rounded-lg transition-all group relative ${
                    currentConversationId === conv.id
                      ? 'bg-white/20'
                      : 'hover:bg-white/10'
                  }`}
                >
                  <div className="flex items-start gap-2">
                    <MessageSquare className="w-4 h-4 mt-0.5 flex-shrink-0" />
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-medium truncate">{conv.title}</p>
                      <p className="text-xs text-gray-400 mt-0.5">
                        {formatDistanceToNow(conv.updated_at, { addSuffix: true })}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={(e) => handleDeleteConversation(e, conv.id)}
                      className="opacity-0 group-hover:opacity-100 p-1 hover:bg-red-500/20 rounded transition-all"
                    >
                      <Trash2 className="w-3.5 h-3.5 text-red-400" />
                    </button>
                  </div>
                </motion.button>
              ))
            )}
          </AnimatePresence>
        </div>

        {/* Footer */}
        <div className="border-t border-gray-800 p-3 space-y-2">
          <button
            type="button"
            onClick={toggleDarkMode}
            aria-label={isDarkMode ? 'Switch to light mode' : 'Switch to dark mode'}
            className="w-full flex items-center gap-2 px-3 py-2 hover:bg-white/10 rounded-lg transition-colors text-sm"
          >
            {isDarkMode ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            <span>{isDarkMode ? 'Light mode' : 'Dark mode'}</span>
          </button>

          {user && (
            <div className="flex items-center gap-3 px-3 py-2 bg-white/5 rounded-lg">
              <div className="w-8 h-8 bg-gradient-to-br from-blue-400 to-purple-500 rounded-full flex items-center justify-center">
                <User className="w-4 h-4" />
              </div>
              <div className="flex-1 min-w-0">
                <p className="text-sm font-medium truncate">User</p>
              </div>
              <button
                type="button"
                onClick={logout}
                className="p-1.5 hover:bg-red-500/20 rounded transition-colors"
                title="Logout"
                aria-label="Logout"
              >
                <LogOut className="w-4 h-4 text-red-400" />
              </button>
            </div>
          )}
        </div>
      </motion.aside>
    </>
  );
});

Sidebar.displayName = 'Sidebar';
