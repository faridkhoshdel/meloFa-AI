import ChatWindow from './components/ChatWindow'

function App() {
  return (
    <div className="min-h-screen bg-zinc-950 flex items-center justify-center p-4 font-sans">
      <div className="w-full max-w-5xl h-[90vh] bg-[#09090b] rounded-2xl shadow-2xl overflow-hidden border border-zinc-800">
        <ChatWindow />
      </div>
    </div>
  )
}

export default App