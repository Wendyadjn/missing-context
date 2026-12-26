using System;
using System.IO;
using System.Threading;
using System.Speech.Recognition;
using System.Globalization;
class WinSpeech {
 static int Main() {
  try {
   using(var audio=new MemoryStream())
   using(var done=new ManualResetEvent(false))
   using(var engine=new SpeechRecognitionEngine(CultureInfo.GetCultureInfo("zh-CN"))) {
    Console.OpenStandardInput().CopyTo(audio); audio.Position=0;
    engine.LoadGrammar(new DictationGrammar()); engine.SetInputToWaveStream(audio);
    bool failed=false;
    engine.SpeechRecognized+=(sender,e)=>{
     var clip=e.Result.Audio;
     var start=clip.AudioPosition;
     Console.WriteLine("{0}\t{1}\t{2}",start.Ticks,(start+clip.Duration).Ticks,Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes(e.Result.Text)));
    };
    engine.RecognizeCompleted+=(sender,e)=>{failed=e.Error!=null;done.Set();};
    engine.RecognizeAsync(RecognizeMode.Multiple);
    if (!done.WaitOne(40000)) return 3;
    return failed?2:0;
   }
  } catch(Exception e) {Console.Error.WriteLine(e.GetType().Name); return 1;}
 }
}
