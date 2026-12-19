import React, { useEffect, useState } from 'react';
import { AlertCircle, CheckCircle2, FileText, Loader2, Upload, X } from 'lucide-react';
import { useDemo } from '../context/DemoContext';

export const AuthUploadModal: React.FC = () => {
  const { authModal, closeAuthModal, completeAuthAndUpload } = useDemo();
  const [email, setEmail] = useState('raka.pratama@email.id');
  const [selectedFile, setSelectedFile] = useState('Raka_Pratama_CV_2026.pdf');
  const [selectedSize, setSelectedSize] = useState<number | undefined>(151552);
  const [isParsing, setIsParsing] = useState(false);
  const [parseError, setParseError] = useState<string | null>(null);

  useEffect(() => {
    if (authModal.open) {
      setIsParsing(false);
      if (authModal.forceSimulateError) {
        setSelectedFile('IMG_Scanned_CV_CamScanner.pdf');
        setParseError(
          "Couldn't read text from 'IMG_Scanned_CV_CamScanner.pdf'. This looks like a scanned image PDF. Please upload a text-based PDF or DOCX file."
        );
      } else {
        setSelectedFile('Raka_Pratama_CV_2026.pdf');
        setParseError(null);
      }
    }
  }, [authModal.open, authModal.forceSimulateError]);

  if (!authModal.open) return null;

  const handleUploadAndMatch = (simulateScanError = false) => {
    setParseError(null);
    setIsParsing(true);
    setTimeout(() => {
      setIsParsing(false);
      if (simulateScanError) {
        setSelectedFile('IMG_Scanned_CV_CamScanner.pdf');
        setParseError(
          "Couldn't read text from 'IMG_Scanned_CV_CamScanner.pdf'. This looks like a scanned image PDF. Please upload a text-based PDF or DOCX file."
        );
        return;
      }
      completeAuthAndUpload(selectedFile, email, selectedSize);
    }, 900);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 p-4 backdrop-blur-[2px] no-print">
      <div
        role="dialog"
        aria-modal="true"
        className="w-full max-w-md rounded-[16px] border border-[#E2E8F0] bg-white p-6 shadow-xl"
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <span className="inline-flex items-center rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2.5 py-0.5 text-xs font-semibold text-[#3730A3]">
              1-step setup · Free beta
            </span>
            <h2 className="mt-2 text-lg font-bold tracking-tight text-[#0F172A]">
              Sign in & match your resume
            </h2>
            {authModal.reason && (
              <p className="mt-0.5 text-xs text-[#64748B]">{authModal.reason}</p>
            )}
          </div>
          <button
            type="button"
            onClick={closeAuthModal}
            className="rounded-[10px] p-1.5 text-[#64748B] hover:bg-[#F1F5F9] hover:text-[#0F172A] transition"
            aria-label="Close modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <p className="mt-3 text-sm leading-relaxed text-[#475569]">
          Upload your resume once (PDF or DOCX). We store your file privately in your account and
          extract your real experience for matching and tailoring—no repeat uploads or made-up
          claims.
        </p>

        <div className="mt-4 space-y-3">
          <div>
            <label className="block text-xs font-medium text-[#475569]">
              Work or personal email
            </label>
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="mt-1 w-full rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-sm text-[#0F172A] focus:border-[#4F46E5] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#4F46E5]/15"
            />
          </div>

          <div>
            <div className="flex items-center justify-between">
              <label className="block text-xs font-medium text-[#475569]">
                Resume file (PDF / DOCX · max 5 MB)
              </label>
              <span className="text-[11px] text-[#64748B]">1 parse / day</span>
            </div>

            <div className="mt-1 rounded-[12px] border border-dashed border-[#CBD5E1] bg-[#F8FAFC] p-3.5">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] border border-[#C7D2FE] bg-[#EEF2FF] text-[#4F46E5]">
                    <FileText className="h-4 w-4" />
                  </div>
                  <div className="min-w-0">
                    <p className="truncate text-xs font-medium text-[#0F172A]">{selectedFile}</p>
                    <p className="text-[11px] text-[#64748B]">
                      {parseError ? 'Unreadable image scan' : 'Text layer detected · 148 KB'}
                    </p>
                  </div>
                </div>
                <label className="shrink-0 cursor-pointer rounded-[10px] border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#475569] hover:border-[#C7D2FE] hover:text-[#0F172A] transition">
                  Change
                  <input
                    type="file"
                    accept=".pdf,.docx"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) {
                        setSelectedFile(f.name);
                        setSelectedSize(f.size);
                        setParseError(null);
                      }
                    }}
                  />
                </label>
              </div>
            </div>
          </div>

          {parseError && (
            <div className="rounded-[12px] border border-[#FECACA] bg-[#FEF2F2] p-3 text-xs text-[#991B1B]">
              <div className="flex items-start gap-2">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-[#DC2626]" />
                <div className="space-y-1.5">
                  <p className="font-semibold">Couldn't read text from this PDF</p>
                  <p className="text-[#991B1B]/90 leading-relaxed">{parseError}</p>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedFile('Raka_Pratama_CV_2026.pdf');
                      setParseError(null);
                    }}
                    className="inline-flex items-center gap-1 font-semibold text-[#991B1B] underline underline-offset-2"
                  >
                    Use sample readable PDF (Raka_Pratama_CV_2026.pdf)
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>

        <div className="mt-5 flex flex-col gap-2">
          <button
            type="button"
            disabled={isParsing || !email.trim()}
            onClick={() => handleUploadAndMatch(false)}
            className="inline-flex w-full items-center justify-center gap-2 rounded-[10px] bg-[#4F46E5] px-4 py-2.5 text-sm font-semibold text-white shadow-2xs transition hover:bg-[#4338CA] disabled:opacity-50"
          >
            {isParsing ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Extracting roles & skills...
              </>
            ) : (
              <>
                <Upload className="h-4 w-4" />
                Continue & Show My Matches
              </>
            )}
          </button>

          <div className="flex items-center justify-between pt-1 text-[11px] text-[#64748B]">
            <span className="inline-flex items-center gap-1">
              <CheckCircle2 className="h-3.5 w-3.5 text-[#059669]" />
              Stored privately · Remove anytime
            </span>
            <button
              type="button"
              onClick={() => handleUploadAndMatch(true)}
              className="text-[#64748B] underline decoration-dotted underline-offset-2 hover:text-[#0F172A]"
            >
              Test scanned-PDF error
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
